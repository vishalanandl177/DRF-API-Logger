import os
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from test_core import wait_for

from api_logger import CallbackSink, LoggerConfig, coordinator
from api_logger.delivery import Runtime


class Lifecycle(unittest.TestCase):
    def test_eligible_request_restores_capture_expiry_while_output_is_blocked(self):
        from api_logger.capture import Buffer

        blocked = threading.Event()
        release = threading.Event()

        def slow_sink(event):
            blocked.set()
            release.wait(5)

        runtime = Runtime(
            LoggerConfig(capture_headers=True, capture_max_age_seconds=0.01),
            CallbackSink(slow_sink),
        )
        self.addCleanup(runtime.close)
        self.addCleanup(release.set)
        runtime.emit({"ok": 1})
        self.assertTrue(blocked.wait(2))
        worker = runtime.worker
        pending = Buffer(runtime, 32, True)
        with patch.object(runtime, "maintain", side_effect=SystemExit):
            pending.observe(b"test")
            wait_for(lambda: not coordinator.status()["coordinator_alive"])
        runtime.start()  # The next eligible HTTP request.
        wait_for(lambda: pending.reason == "expired")
        self.assertIs(worker, runtime.worker)
        self.assertEqual(runtime.status()["capture_bytes"], 0)

    def test_next_lifespan_waits_for_previous_worker_to_exit(self):
        busy = threading.Event()
        release = threading.Event()
        seen = []

        def consume(event):
            seen.append(event["session"])
            busy.set()
            release.wait(2)

        runtime = Runtime(LoggerConfig(flush_timeout_seconds=0), CallbackSink(consume))
        self.addCleanup(runtime.close)
        self.addCleanup(release.set)
        with runtime.lifespan_owner() as first:
            runtime.start(first)
            runtime.emit({"session": 1})
            self.assertTrue(busy.wait(1))
            old_worker = runtime.worker
            runtime.close(first)
        with runtime.lifespan_owner() as second:
            runtime.start(second)
            self.assertFalse(runtime.emit({"session": 2}))
            self.assertIs(runtime.worker, old_worker)
            release.set()
            old_worker.join(1)
            self.assertFalse(old_worker.is_alive())
            runtime.start()  # Next eligible HTTP request after the sink returned.
            self.assertTrue(runtime.emit({"session": 2}))
            wait_for(lambda: runtime.status()["delivered"] == 2)
            runtime.close(second)
        self.assertEqual(seen, [1, 2])

    def test_capture_only_coordinator_is_replaced_after_confirmed_exit(self):
        runtime = Runtime(
            LoggerConfig(recovery_enabled=False, capture_headers=True),
            CallbackSink(lambda e: None),
        )
        self.addCleanup(runtime.close)
        original = runtime.maintain
        fault = threading.Event()
        release_fault = threading.Event()
        self.addCleanup(release_fault.set)

        def maintain(now):
            if not fault.is_set():
                fault.set()
                release_fault.wait(1)
                raise SystemExit("never disclose this")
            original(now)

        runtime.maintain = maintain
        runtime.start()
        before = coordinator.status()["coordinator_generation"]
        self.assertTrue(fault.wait(1))
        release_fault.set()
        wait_for(
            lambda: (
                runtime.status()["coordinator_generation"] > before
                and runtime.status()["coordinator_alive"]
            )
        )
        # The existing worker, rather than a replacement worker, owns the recovery.
        self.assertEqual(runtime.status()["worker_restarts"], 0)

    def test_import_does_not_load_frameworks_or_start_threads(self):
        code = """import sys, threading
before = threading.active_count()
import api_logger
from api_logger.masking import sensitive
assert sensitive("access_token", {"token"})
assert threading.active_count() == before
assert not any(name in sys.modules for name in ('django','flask','fastapi','starlette'))
assert 'api_logger.delivery' not in sys.modules
assert 'api_logger.instrumentation' not in sys.modules
assert all(name in dir(api_logger) for name in api_logger.__all__)
from api_logger import instrumentation
assert all(getattr(api_logger, name) is getattr(instrumentation, name)
           for name in ('ashutdown', 'get_status', 'instrument', 'shutdown'))
"""
        subprocess.run(
            [sys.executable, "-c", code], check=True, timeout=5, capture_output=True
        )

    def test_public_facade_attributes_remain_discoverable(self):
        import api_logger

        self.assertTrue(set(api_logger.__all__).issubset(dir(api_logger)))
        with self.assertRaises(AttributeError):
            _ = api_logger.unknown_public_attribute

    def test_one_half_open_probe_and_discard_releases_permit(self):
        runtime = Runtime(
            LoggerConfig(recovery_initial_backoff_seconds=0.01),
            CallbackSink(lambda e: None),
        )
        self.addCleanup(runtime.close)
        runtime.start()
        with runtime.lock:
            runtime.circuit = "open"
            runtime.retry_at = 0
        ticket = runtime.reserve()
        self.assertIsNotNone(ticket)
        self.assertIsNone(runtime.reserve())
        runtime.discard(ticket)
        self.assertIsNotNone(runtime.reserve())

    def test_old_reservation_cannot_bypass_new_open_circuit(self):
        runtime = Runtime(LoggerConfig(), CallbackSink(lambda e: None))
        self.addCleanup(runtime.close)
        ticket = runtime.reserve()
        with runtime.lock:
            runtime.circuit = "open"
            runtime.retry_at = time.monotonic() + 30
        self.assertFalse(runtime.emit({"ok": 1}, ticket))
        self.assertEqual(runtime.status()["pending_bytes"], 0)

    def test_recovery_disabled_never_admits_open_circuit_probe(self):
        runtime = Runtime(
            LoggerConfig(recovery_enabled=False), CallbackSink(lambda e: None)
        )
        self.addCleanup(runtime.close)
        runtime.start()
        with runtime.lock:
            runtime.circuit = "open"
        self.assertIsNone(runtime.reserve())

    def test_coordinator_per_runtime_fault_does_not_kill_others(self):
        runtime = Runtime(LoggerConfig(), CallbackSink(lambda e: None))
        self.addCleanup(runtime.close)
        with patch.object(runtime, "maintain", side_effect=ValueError("not emitted")):
            runtime.start()
            wait_for(
                lambda: runtime.status()["diagnostics"].get("maintenance_error", 0) > 0
            )
        self.assertTrue(runtime.status()["coordinator_alive"])

    def test_concurrent_reservation_count_bound(self):
        runtime = Runtime(LoggerConfig(queue_capacity=4), CallbackSink(lambda e: None))
        self.addCleanup(runtime.close)
        runtime.start()
        barrier = threading.Barrier(17)
        tickets = []

        def request():
            barrier.wait()
            tickets.append(runtime.reserve())

        workers = [threading.Thread(target=request) for _ in range(16)]
        for worker in workers:
            worker.start()
        barrier.wait()
        for worker in workers:
            worker.join(2)
        self.assertEqual(sum(t is not None for t in tickets), 4)
        self.assertEqual(runtime.status()["pending_count"], 4)

    @unittest.skipUnless(hasattr(os, "fork"), "fork is exercised by Linux CI")
    def test_fork_drops_parent_queue_and_replaces_inherited_locks(self):
        runtime = Runtime(LoggerConfig(), CallbackSink(lambda e: None))
        self.addCleanup(runtime.close)
        runtime.start()
        runtime.lock.acquire()
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(read_fd)
                status = runtime.status()
                os.write(write_fd, str(status["pending_count"]).encode())
                os._exit(0)
            except BaseException:  # noqa: BLE001 - child reports every failure via exit status
                os._exit(1)
        runtime.lock.release()
        os.close(write_fd)
        try:
            import select

            self.assertTrue(select.select([read_fd], [], [], 3)[0])
            self.assertEqual(os.read(read_fd, 10), b"0")
        finally:
            os.close(read_fd)
            os.waitpid(pid, 0)
