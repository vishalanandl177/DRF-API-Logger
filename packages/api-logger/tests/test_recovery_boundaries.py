"""Deterministic supervision, shutdown and retained-state failure scenarios."""

import asyncio
import io
import unittest
import weakref
from collections import deque
from threading import Event
from unittest.mock import Mock, patch

from test_core import wait_for

from api_logger import (
    CallbackSink,
    LoggerConfig,
    coordinator,
    instrument,
    instrumentation,
    shutdown,
)
from api_logger.asgi import ASGILogger
from api_logger.capture import Buffer
from api_logger.delivery import Runtime
from api_logger.processing import headers, query
from api_logger.wsgi import WSGILogger


class RecoveryBoundaries(unittest.TestCase):
    def test_initial_thread_construction_failure_recovers_with_restart_budget(self):
        events = []
        runtime = Runtime(
            LoggerConfig(worker_restart_limit=1, worker_restart_window_seconds=10),
            CallbackSink(events.append),
        )
        self.addCleanup(runtime.close)
        with (
            patch.object(coordinator, "register"),
            patch("api_logger.delivery.time.monotonic", return_value=19),
            patch(
                "api_logger.delivery.threading.Thread", side_effect=RuntimeError
            ) as thread,
        ):
            runtime.start()
            self.assertIsNone(runtime.worker)
            self.assertTrue(runtime.emit({"sequence": 1}))
            runtime.maintain(19.9)
            self.assertEqual(thread.call_count, 1)
            runtime.maintain(20)
            self.assertEqual(thread.call_count, 2)
            runtime.maintain(21)
            runtime.maintain(29.9)
            self.assertEqual(thread.call_count, 2)
            self.assertTrue(runtime.status()["recovery_exhausted"])
            self.assertEqual(runtime.status()["diagnostics"]["worker_start_error"], 2)
        runtime.maintain(30)
        wait_for(lambda: runtime.status()["delivered"] == 1)
        self.assertEqual(runtime.status()["worker_restarts"], 2)
        self.assertEqual(runtime.status()["pending_count"], 0)
        self.assertEqual(events, [{"sequence": 1}])

    def test_request_recovers_when_initial_worker_and_supervisor_startup_fail(self):
        events = []
        runtime = Runtime(LoggerConfig(), CallbackSink(events.append))
        self.addCleanup(runtime.close)
        with (
            patch.object(coordinator, "register", side_effect=RuntimeError),
            patch("api_logger.delivery.time.monotonic", return_value=10),
            patch("api_logger.delivery.threading.Thread", side_effect=RuntimeError),
        ):
            self.assertTrue(runtime.emit({"sequence": 1}))
        with (
            patch("api_logger.delivery.time.monotonic", return_value=11),
            patch.object(
                coordinator, "register", wraps=coordinator.register
            ) as register,
        ):
            self.assertTrue(runtime.emit({"sequence": 2}))
            register.assert_called_once_with(runtime)
        wait_for(lambda: runtime.status()["delivered"] == 2)
        self.assertEqual(events, [{"sequence": 1}, {"sequence": 2}])
        self.assertEqual(runtime.status()["worker_restarts"], 1)

    def test_initial_thread_failure_honors_disabled_recovery(self):
        runtime = Runtime(
            LoggerConfig(recovery_enabled=False), CallbackSink(lambda event: None)
        )
        self.addCleanup(runtime.close)
        with patch(
            "api_logger.delivery.threading.Thread", side_effect=RuntimeError
        ) as thread:
            runtime.start()
            runtime.maintain(10**12)
            runtime.emit({"sequence": 1})
            self.assertEqual(thread.call_count, 1)
        self.assertEqual(runtime.status()["worker_restarts"], 0)

    def test_disabled_and_closed_runtime_cannot_start(self):
        runtime = Runtime(LoggerConfig(enabled=False), CallbackSink(lambda event: None))
        runtime.start()
        self.assertIsNone(runtime.worker)
        runtime.close()
        runtime.start()
        self.assertEqual(runtime.state, "closed")
        active = Runtime(LoggerConfig(), CallbackSink(lambda event: None))
        active.close()
        active.start()
        self.assertIsNone(active.worker)
        self.assertEqual(active.state, "closed")

    def test_half_open_probe_requires_a_live_worker(self):
        runtime = Runtime(LoggerConfig(), CallbackSink(lambda event: None))
        self.addCleanup(runtime.close)
        with (
            patch.object(runtime, "_start_worker_locked"),
            patch.object(coordinator, "register"),
        ):
            runtime.start()
        runtime.circuit = "open"
        runtime.retry_at = 0
        self.assertIsNone(runtime.reserve())
        self.assertEqual(runtime.status()["dropped"], 1)
        self.assertEqual(runtime.status()["pending_bytes"], 0)

    def test_dead_worker_reconciles_owned_ticket_before_restart(self):
        runtime = Runtime(LoggerConfig(), CallbackSink(lambda event: None))
        self.addCleanup(runtime.close)
        with (
            patch.object(runtime, "_start_worker_locked"),
            patch.object(coordinator, "register"),
        ):
            runtime.start()
        ticket = runtime.reserve()
        runtime.inflight = ticket
        runtime.sink_started = 1
        runtime.worker = Mock()
        runtime.worker.is_alive.return_value = False
        runtime.restarts.append(0)
        with patch.object(runtime, "_start_worker_locked") as restart:
            runtime.maintain(301)
        restart.assert_called_once()
        status = runtime.status()
        self.assertEqual(status["pending_count"], 0)
        self.assertEqual(status["failed"], 1)
        self.assertEqual(status["worker_restarts"], 1)
        self.assertEqual(status["circuit"], "open")
        self.assertEqual(list(runtime.restarts), [301])
        self.assertIsNone(runtime.inflight)

    def test_coordinator_failure_does_not_stop_delivery_worker(self):
        events = []
        runtime = Runtime(LoggerConfig(), CallbackSink(events.append))
        self.addCleanup(runtime.close)
        with patch.object(
            coordinator, "ensure_alive", side_effect=RuntimeError("private")
        ):
            runtime.start()
            self.assertTrue(runtime.emit({"ok": 1}))
            wait_for(
                lambda: (
                    runtime.status()["diagnostics"].get("coordinator_start_error", 0)
                    >= 2
                )
            )
            self.assertEqual(events, [{"ok": 1}])
        runtime.close()
        self.assertEqual(runtime.status()["pending_count"], 0)

    def test_coordinator_start_failure_has_a_cooldown_then_retries(self):
        owner = Mock()
        with (
            patch.object(coordinator, "_owners", weakref.WeakSet([owner])),
            patch.object(coordinator, "_thread", None),
            patch.object(coordinator, "_restarts", deque()),
            patch.object(coordinator, "_generation", 0),
            patch.object(coordinator, "retry_at", None),
            patch.object(coordinator.time, "monotonic", return_value=1) as clock,
            patch.object(coordinator.threading, "Thread") as thread,
        ):
            thread.side_effect = [RuntimeError(), Mock()]
            with self.assertRaises(RuntimeError):
                coordinator.ensure_alive()
            coordinator.ensure_alive()
            self.assertEqual(thread.call_count, 1)
            clock.return_value = 2
            coordinator.ensure_alive()
            self.assertEqual(thread.call_count, 2)
            self.assertIsNone(coordinator.retry_at)

    def test_async_sink_result_and_failed_flush_remain_contained(self):
        coroutines = []

        async def result():
            return None

        class Sink:
            def emit(self, event):
                coroutine = result()
                coroutines.append(coroutine)
                return coroutine

            def flush(self, timeout):
                raise SystemExit("private")

        runtime = Runtime(LoggerConfig(), Sink())
        self.addCleanup(runtime.close)
        runtime.emit({"ok": 1})
        wait_for(lambda: runtime.status()["failed"] == 1)
        runtime.close()
        self.assertIsNone(coroutines[0].cr_frame)
        self.assertEqual(runtime.status()["diagnostics"], {"flush_error": 1})
        self.assertEqual(runtime.status()["pending_count"], 0)

    def test_completed_sink_return_released_while_next_callback_stalls(self):
        entered, resume = Event(), Event()
        previous = []

        class SinkReturn:
            def __init__(self):
                self.data = bytearray(1024 * 1024)

        class Sink:
            def emit(self, event):
                if not previous:
                    result = SinkReturn()
                    previous.append(weakref.ref(result))
                    return result
                entered.set()
                resume.wait(2)

        runtime = Runtime(LoggerConfig(), Sink())
        try:
            self.assertTrue(runtime.emit({"first": True}))
            self.assertTrue(runtime.emit({"second": True}))
            self.assertTrue(entered.wait(2))
            self.assertIsNone(previous[0]())
        finally:
            resume.set()
            runtime.close()

    def test_failed_sink_releases_discarded_queue_payload(self):
        entered, fail = Event(), Event()

        class FailingSink:
            def emit(self, event):
                entered.set()
                fail.wait(2)
                raise RuntimeError("test failure")

        runtime = Runtime(LoggerConfig(), FailingSink())
        try:
            self.assertTrue(runtime.emit({"first": True}))
            self.assertTrue(entered.wait(2))
            self.assertTrue(runtime.emit({"discard": "x" * 2048}))
            with runtime.lock:
                discarded = weakref.ref(runtime.queue[0][1])
            fail.set()
            wait_for(lambda: runtime.status()["failed"] == 1)
            self.assertEqual(runtime.status()["pending_bytes"], 0)
            self.assertIsNone(discarded())
        finally:
            fail.set()
            runtime.close()

    def test_expiration_while_observer_waits_for_lock_cannot_retain_more_bytes(self):
        runtime = Runtime(
            LoggerConfig(recovery_enabled=False), CallbackSink(lambda event: None)
        )
        runtime.start()
        self.addCleanup(runtime.close)
        buffer = Buffer(runtime, 32, True)
        original = runtime.lock

        class ExpiringLock:
            def __enter__(self):
                original.acquire()
                buffer.reason = "expired"

            def __exit__(self, *args):
                original.release()

        with patch.object(runtime, "lock", ExpiringLock()):
            buffer.observe(b"secret")
        self.assertEqual(runtime.status()["capture_bytes"], 0)
        self.assertEqual(bytes(buffer.data), b"")

    def test_reset_inherited_setup_lock_before_instrumenting(self):
        old_lock = Mock()
        old_lock.__enter__ = Mock(side_effect=AssertionError("inherited lock"))
        with patch.multiple(instrumentation, _pid=-1, _lock=old_lock):
            app = instrument(
                lambda *args: [], protocol="wsgi", config=LoggerConfig(enabled=False)
            )
            self.addCleanup(shutdown, app)
            self.assertIsNot(instrumentation._lock, old_lock)
        old_lock.__enter__.assert_not_called()

    def test_disabled_callable_without_attributes_keeps_passthrough_wrapper(self):
        class App:
            __slots__ = ()

            def __call__(self, environ, start):
                return environ

        app = App()
        wrapped = instrument(app, protocol="wsgi", config=LoggerConfig(enabled=False))
        self.addCleanup(shutdown, wrapped)
        self.assertIsNot(wrapped, app)
        environ = {}
        self.assertIs(wrapped(environ, None), environ)

    def test_coordinator_generation_restart_cap_and_process_reset(self):
        # Preserve globals and do not replace a live coordinator's state.
        wait_for(lambda: not coordinator.status()["coordinator_alive"])
        names = ("_pid", "_lock", "_owners", "_thread", "_generation", "_restarts", "retry_at")
        original = {name: getattr(coordinator, name) for name in names}
        try:
            coordinator._pid = -1
            coordinator._lock = Mock()
            self.assertFalse(coordinator.status()["coordinator_alive"])
            self.assertIsNot(coordinator._lock, original["_lock"])
            owner = Mock()
            coordinator._owners = weakref.WeakSet([owner])
            coordinator._thread = Mock()
            coordinator._thread.is_alive.return_value = False
            coordinator._restarts = deque([2, 3, 4])
            with (
                patch.object(coordinator.time, "monotonic", return_value=301) as clock,
                patch.object(coordinator.threading, "Thread") as thread,
            ):
                coordinator.ensure_alive()
                thread.assert_not_called()
                clock.return_value = 302
                coordinator.ensure_alive()
                thread.return_value.start.assert_called_once()
            self.assertEqual(list(coordinator._restarts), [3, 4, 302])
            coordinator._run(-1)

            class BrokenLock:
                def __enter__(self):
                    raise RuntimeError("private")

                def __exit__(self, *args):
                    pass

            with (
                patch.object(coordinator, "_lock", BrokenLock()),
                patch.object(coordinator.time, "sleep", side_effect=SystemExit),
            ):
                with self.assertRaises(SystemExit):
                    coordinator._run(coordinator._generation)
        finally:
            for name, value in original.items():
                setattr(coordinator, name, value)

    def test_malformed_headers_and_query_remain_private_and_replayable(self):
        for source in ([(b"key",)], [(1, b"value")]):
            observed, replay = headers(source, LoggerConfig())
            self.assertEqual(observed, [])
            self.assertIs(replay, source)
        self.assertEqual(
            query(b"private=\xff", LoggerConfig(), frozenset()), (None, "invalid_query")
        )

    def test_wsgi_write_callback_and_invalid_length_preserve_body(self):
        events, written = [], []
        runtime = Runtime(
            LoggerConfig(capture_request_body=True, capture_response_body=True),
            CallbackSink(events.append),
        )
        self.addCleanup(runtime.close)
        body = b'{"password":"secret"}'

        def app(environ, start):
            self.assertEqual(environ["wsgi.input"].read(), body)
            write = start("200 OK", [("Content-Type", "application/json")])
            write(body)
            return []

        def start(status, response_headers, exc_info=None):
            return written.append

        result = WSGILogger(app, runtime)(
            {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": "/",
                "CONTENT_TYPE": "application/json",
                "CONTENT_LENGTH": "unknown",
                "wsgi.input": io.BytesIO(body),
            },
            start,
        )
        self.assertEqual(list(result), [])
        result.close()
        runtime.close()
        self.assertEqual(written, [body])
        self.assertEqual(events[0]["request_body"], {"password": "***FILTERED***"})
        self.assertEqual(events[0]["response_body"], {"password": "***FILTERED***"})

    def test_disabled_asgi_wrapper_never_starts_runtime(self):
        runtime = Runtime(LoggerConfig(enabled=False), CallbackSink(lambda event: None))
        scope = {"type": "http"}

        async def app(actual, receive, send):
            return actual

        self.assertIs(asyncio.run(ASGILogger(app, runtime)(scope, None, None)), scope)
        self.assertEqual(runtime.state, "created")
        self.assertIsNone(runtime.worker)
