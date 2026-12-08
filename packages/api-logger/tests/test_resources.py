import json
import threading
import time
import unittest

from test_core import wait_for

from api_logger import CallbackSink, LoggerConfig
from api_logger.capture import Buffer
from api_logger.delivery import Runtime
from api_logger.pipeline import RequestState


class Resources(unittest.TestCase):
    def test_optional_headers_and_query_expire_without_response(self):
        runtime = self.runtime(
            capture_headers=True, capture_query=True, capture_max_age_seconds=0.01
        )
        state = RequestState(
            runtime, "asgi", "GET", "/", [("x-extra", "value")], b"key=value"
        )
        self.assertGreater(runtime.status()["capture_bytes"], 0)
        wait_for(lambda: runtime.status()["capture_bytes"] == 0)
        state.finish()
        wait_for(lambda: bool(self.events))
        self.assertEqual(self.events[0]["omitted"]["request_headers"], "expired")
        self.assertEqual(self.events[0]["omitted"]["query"], "expired")

    def runtime(self, **options):
        self.events = []
        runtime = Runtime(LoggerConfig(**options), CallbackSink(self.events.append))
        runtime.start()
        self.addCleanup(runtime.close)
        return runtime

    def test_capture_expires_without_io_and_recovery_disabled(self):
        runtime = self.runtime(
            capture_request_body=True,
            recovery_enabled=False,
            capture_max_age_seconds=0.01,
        )
        buffer = Buffer(runtime, 100, True)
        buffer.observe(b"partial")
        self.assertEqual(runtime.status()["capture_bytes"], 7)
        wait_for(lambda: runtime.status()["capture_bytes"] == 0)
        self.assertEqual(buffer.reason, "expired")
        buffer.observe(b"remainder", True)
        self.assertEqual(runtime.status()["capture_bytes"], 0)

    def test_capture_budget_slots_and_oversize(self):
        runtime = self.runtime(
            capture_request_body=True, capture_budget_bytes=8, capture_max_buffers=1
        )
        first, second = Buffer(runtime, 8, True), Buffer(runtime, 8, True)
        first.observe(b"1234")
        second.observe(b"1")
        self.assertEqual(second.reason, "buffer_limit")
        first.observe(b"56789")
        self.assertEqual(first.reason, "oversize")
        self.assertEqual(runtime.status()["capture_bytes"], 0)

    def test_claimed_buffer_not_expired_until_release(self):
        runtime = self.runtime(capture_request_body=True)
        buffer = Buffer(runtime, 100, True)
        buffer.observe(b'{"ok":1}', True)
        value, _reason = buffer.parse("application/json", "", frozenset())
        runtime.maintain(time.monotonic() + 100)
        self.assertEqual(runtime.status()["capture_bytes"], 8)
        self.assertEqual(value, {"ok": 1})
        buffer.release()
        self.assertEqual(runtime.status()["capture_bytes"], 0)

    def test_processing_busy_emits_metadata_and_releases_capture(self):
        runtime = self.runtime(capture_request_body=True, processing_concurrency=1)
        runtime.processing.acquire()
        state = RequestState(
            runtime, "asgi", "POST", "/", [("content-type", "application/json")]
        )
        state.request.observe(b'{"ok":1}', True)
        state.finish()
        runtime.processing.release()
        wait_for(lambda: bool(self.events))
        self.assertEqual(self.events[0]["omitted"]["payload"], "processing_busy")
        self.assertEqual(runtime.status()["capture_bytes"], 0)

    def test_no_recovery_after_close_and_encoding_reservation_released(self):
        runtime = self.runtime()
        ticket = runtime.reserve()
        runtime.close()
        self.assertFalse(runtime.emit({"ok": 1}, ticket))
        runtime.maintain(time.monotonic() + 100)
        self.assertEqual(runtime.status()["pending_bytes"], 0)
        self.assertFalse(runtime.status()["worker_alive"])

    def test_multiple_lifespan_owners(self):
        runtime = self.runtime()
        first, second = object(), object()
        runtime.start(first)
        runtime.start(second)
        runtime.close(first)
        self.assertEqual(runtime.status()["state"], "running")
        runtime.close(second)
        self.assertEqual(runtime.status()["state"], "closed")

    def test_worker_death_replaced_once_without_event_replay(self):
        errors, attempts = [], []
        original_hook = threading.excepthook
        threading.excepthook = errors.append
        self.addCleanup(setattr, threading, "excepthook", original_hook)

        def sink(event):
            attempts.append(event["n"])
            if len(attempts) == 1:
                raise SystemExit()

        runtime = Runtime(
            LoggerConfig(
                recovery_initial_backoff_seconds=0.01, recovery_max_backoff_seconds=0.01
            ),
            CallbackSink(sink),
        )
        self.addCleanup(runtime.close)
        runtime.emit({"n": 1})
        wait_for(lambda: runtime.status()["worker_restarts"] == 1)
        # Replacement does not waive the sink's independent retry deadline.
        wait_for(lambda: time.monotonic() >= runtime.retry_at)
        self.assertTrue(runtime.emit({"n": 2}))
        wait_for(lambda: runtime.status()["delivered"] == 1)
        self.assertEqual(attempts, [1, 2])
        self.assertEqual(errors, [])
        self.assertEqual(runtime.status()["diagnostics"]["worker_exited"], 1)

    def test_policy_cannot_enable_disabled_capture(self):
        runtime = self.runtime(
            policy={"default": {"request_body": True, "headers": True}}
        )
        state = RequestState(
            runtime, "wsgi", "POST", "/", [("authorization", "secret")]
        )
        state.request.observe(b'{"secret":"value"}', True)
        state.finish()
        wait_for(lambda: bool(self.events))
        self.assertNotIn("secret", json.dumps(self.events))

    def test_structure_limit_and_invalid_json_never_emit_prefix(self):
        for body in (b'{"secret":"value"', b"[[[[1]]]]"):
            runtime = self.runtime(capture_request_body=True, max_json_depth=2)
            state = RequestState(
                runtime, "wsgi", "POST", "/", [("content-type", "application/json")]
            )
            state.request.observe(body, True)
            state.finish()
            wait_for(lambda: bool(self.events))
            self.assertNotIn("request_body", self.events[0])
            self.assertEqual(
                self.events[0]["omitted"]["request_body"], "invalid_json_or_structure"
            )

    def test_pid_reset_does_not_acquire_inherited_lock(self):
        runtime = self.runtime()
        runtime.close()
        runtime.lock.acquire()
        old = runtime.lock
        runtime.pid = -1
        try:
            self.assertEqual(runtime.status()["state"], "created")
            self.assertIsNot(runtime.lock, old)
        finally:
            old.release()
