"""A worker that forks during output must never touch either process's runtime."""

import os
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from api_logger import LoggerConfig, delivery
from api_logger.events import MetadataSnapshot


class ForkedWorker(unittest.TestCase):
    def test_process_ownership_around_encoding_output_and_flush(self):
        for phase in (
            "sink_ok",
            "sink_error",
            "sink_exit",
            "encode_ok",
            "encode_error",
            "flush_error",
        ):
            with self.subTest(phase=phase):
                self._simulate_child(phase)

    def _simulate_child(self, phase):
        pid = os.getpid()
        child_state = []

        class ChildLock:
            def __enter__(self):
                raise AssertionError("inherited worker attempted a child lock")

            def __exit__(self, *args):
                pass

        def fork():
            nonlocal pid
            pid += 1
            runtime._check_pid()
            runtime.lock = ChildLock()
            child_state.append(
                (dict(runtime.counts), dict(runtime.diagnostics), runtime.pending_bytes)
            )

        class Sink:
            def emit(self, event):
                if phase.startswith("sink"):
                    fork()
                if phase == "sink_error":
                    raise RuntimeError("fixture")
                if phase == "sink_exit":
                    raise SystemExit

            def flush(self, remaining):
                if phase == "flush_error":
                    fork()
                    raise RuntimeError("fixture")

        original = delivery._METADATA_ENCODER

        def encode(value):
            fork()
            if phase == "encode_error":
                raise ValueError("fixture")
            return original(value)

        runtime = delivery.Runtime(LoggerConfig(recovery_enabled=False), Sink())
        runtime.state = "running"
        value = (
            MetadataSnapshot(
                datetime.now(timezone.utc),
                "asgi",
                "GET",
                "/",
                200,
                "complete",
                0.1,
                0.01,
                None,
                None,
                None,
                None,
            )
            if phase.startswith("encode")
            else {"fixture": True}
        )
        self.assertTrue(runtime.emit(value))
        runtime.state = "closing"
        runtime.close_deadline = time.monotonic() + 2
        with (
            patch.object(delivery, "os", SimpleNamespace(getpid=lambda: pid)),
            patch.object(delivery, "_METADATA_ENCODER", encode),
        ):
            runtime._run(runtime.generation)
        self.assertEqual(child_state, [({}, {}, 0)])
        self.assertEqual(
            (dict(runtime.counts), dict(runtime.diagnostics), runtime.pending_bytes),
            child_state[0],
        )

    @unittest.skipUnless(hasattr(os, "fork"), "fork is exercised by Linux CI")
    def test_sink_fork_does_not_reconcile_parent_event(self):
        for metadata in (False, True):
            with self.subTest(metadata=metadata):
                self._check_sink_fork(metadata)

    def _check_sink_fork(self, metadata):
        import select
        import signal

        parent = os.getpid()
        read_fd, write_fd = os.pipe()
        child_pid = []

        class ObservedRuntime(delivery.Runtime):
            def _run(self, generation):
                try:
                    return super()._run(generation)
                finally:
                    if os.getpid() != parent:
                        result = (
                            self.counts["accepted"],
                            self.counts["delivered"],
                            len(self.tickets),
                            self.pending_bytes,
                        )
                        os.write(write_fd, repr(result).encode("ascii"))
                        os._exit(0)

        class Sink:
            def emit(self, event):
                child = os.fork()
                if child:
                    child_pid.append(child)
                else:
                    signal.alarm(4)
                    runtime.status()  # initialize this child's independent runtime

        runtime = ObservedRuntime(LoggerConfig(recovery_enabled=False), Sink())
        try:
            runtime.start()
            if metadata:
                self.assertTrue(
                    runtime.publish_metadata(
                        "flask",
                        "GET",
                        "/",
                        200,
                        "complete",
                        time.perf_counter(),
                        None,
                        None,
                        None,
                    )
                )
            else:
                self.assertTrue(runtime.emit({"fixture": True}))
            runtime.close()
            self.assertEqual(runtime.status()["delivered"], 1)
            self.assertTrue(select.select([read_fd], [], [], 4)[0])
            self.assertEqual(os.read(read_fd, 64), b"(0, 0, 0, 0)")
            _, status = os.waitpid(child_pid.pop(), 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        finally:
            runtime.close()
            if child_pid:
                try:
                    os.kill(child_pid[0], signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(child_pid[0], 0)
            os.close(read_fd)
            os.close(write_fd)
