import asyncio
import io
import threading
import unittest
from unittest.mock import patch

from test_core import wait_for

from api_logger import (
    CallbackSink,
    LoggerConfig,
    get_context,
    get_status,
    instrument,
    shutdown,
)
from api_logger.capture import Buffer
from api_logger.delivery import Runtime
from api_logger.pipeline import RequestState
from api_logger.wsgi import Input


class InputContracts(unittest.TestCase):
    def setUp(self):
        self.runtime = Runtime(
            LoggerConfig(capture_request_body=True), CallbackSink(lambda e: None)
        )
        self.runtime.start()
        self.addCleanup(self.runtime.close)
        self.buffer = Buffer(self.runtime, 100, True)

    def test_optional_readinto_stays_absent(self):
        class ReadOnly:
            def read(self, size=-1):
                return b"{}"

        stream = Input(ReadOnly(), self.buffer, None)
        self.assertFalse(hasattr(stream, "readinto"))
        self.assertFalse(hasattr(stream, "readinto1"))
        self.assertEqual(stream.read(), b"{}")
        self.assertTrue(self.buffer.complete)

    def test_zero_read_does_not_claim_completion(self):
        stream = Input(io.BytesIO(b"{}secret"), self.buffer, None)
        self.assertEqual(stream.read(2), b"{}")
        self.assertEqual(stream.read(0), b"")
        self.assertFalse(self.buffer.complete)
        self.assertEqual(stream.read(), b"secret")
        self.assertTrue(self.buffer.complete)

    def test_readlines_and_iteration_observe_exact_bytes(self):
        stream = Input(io.BytesIO(b"one\ntwo\nthree"), self.buffer, None)
        self.assertEqual(stream.readline(), b"one\n")
        self.assertEqual(stream.readlines(), [b"two\n", b"three"])
        self.assertEqual(bytes(self.buffer.data), b"one\ntwo\nthree")
        self.assertTrue(self.buffer.complete)
        self.buffer.release()
        self.buffer = Buffer(self.runtime, 100, True)
        stream = Input(io.BytesIO(b"one\ntwo"), self.buffer, None)
        self.assertEqual(list(stream), [b"one\n", b"two"])
        self.assertTrue(self.buffer.complete)

    def test_optional_read1_and_readinto1(self):
        stream = Input(io.BytesIO(b"abcdef"), self.buffer, 6)
        self.assertEqual(stream.read1(2), b"ab")
        target = bytearray(4)
        self.assertEqual(stream.readinto1(target), 4)
        self.assertEqual(target, b"cdef")
        self.assertEqual(bytes(self.buffer.data), b"abcdef")
        self.assertTrue(self.buffer.complete)


class FailureContracts(unittest.TestCase):
    def test_unhashable_application_uses_identity_for_discovery(self):
        class App:
            __hash__ = None

            def __call__(self, environ, start_response):
                start_response("200 OK", [])
                return []

        original = App()
        wrapper = instrument(original, protocol="wsgi")
        self.addCleanup(shutdown, wrapper)
        self.assertIs(instrument(original, protocol="wsgi"), wrapper)

    def test_worker_start_failure_does_not_escape_request(self):
        runtime = Runtime(
            LoggerConfig(recovery_enabled=False), CallbackSink(lambda e: None)
        )
        with patch.object(
            runtime, "_start_worker_locked", side_effect=RuntimeError("private")
        ):
            runtime.emit({"ok": True})
        runtime.close()
        self.assertEqual(runtime.status()["diagnostics"]["worker_start_error"], 1)
        self.assertEqual(runtime.status()["unflushed"], 1)

    def test_optional_flush_is_on_worker_and_cooperative(self):
        seen = []

        class Sink:
            def emit(self, event):
                seen.append("emit")

            def flush(self, timeout):
                seen.append((threading.current_thread().name, timeout))

        runtime = Runtime(LoggerConfig(), Sink())
        runtime.emit({"ok": 1})
        runtime.close()
        self.assertEqual(seen[0], "emit")
        self.assertEqual(seen[1][0], "api-logger-delivery")
        self.assertLessEqual(seen[1][1], 2)

    def test_oversize_event_has_one_metadata_fallback(self):
        events = []
        runtime = Runtime(
            LoggerConfig(capture_request_body=True, max_event_bytes=512),
            CallbackSink(events.append),
        )
        self.addCleanup(runtime.close)
        runtime.start()
        state = RequestState(
            runtime, "asgi", "POST", "/", [("content-type", "application/json")]
        )
        state.request.observe(b'{"value":"' + b"a" * 1000 + b'"}', True)
        state.finish()
        wait_for(lambda: bool(events))
        self.assertEqual(events[0]["omitted"]["payload"], "event_size")
        self.assertEqual(runtime.status()["dropped"], 0)

    def test_evaluator_failure_drops_and_releases_capture(self):
        runtime = Runtime(
            LoggerConfig(capture_request_body=True), CallbackSink(lambda e: None)
        )
        self.addCleanup(runtime.close)
        runtime.start()
        state = RequestState(runtime, "asgi", "POST", "/", [])
        state.request.observe(b"partial")
        with patch("api_logger.pipeline.evaluate", side_effect=ValueError("secret")):
            state.finish()
        self.assertEqual(runtime.status()["accepted"], 0)
        self.assertEqual(runtime.status()["capture_bytes"], 0)
        self.assertEqual(runtime.status()["diagnostics"]["processing_error"], 1)

    def test_async_sink_callback_rejected(self):
        async def callback(event):
            pass

        with self.assertRaises(TypeError):
            CallbackSink(callback)


class Passthrough(unittest.IsolatedAsyncioTestCase):
    async def test_non_http_and_disabled_preserve_identity(self):
        scopes = []

        async def app(scope, receive, send):
            scopes.append(scope)

        disabled = instrument(app, protocol="asgi", config=LoggerConfig(enabled=False))
        self.assertIs(disabled, app)
        await disabled({"type": "websocket"}, None, None)

        async def other(scope, receive, send):
            scopes.append(scope)

        enabled = instrument(other, protocol="asgi", sink=CallbackSink(lambda e: None))
        self.addCleanup(shutdown, enabled)
        scope = {"type": "websocket"}
        await enabled(scope, None, None)
        self.assertIs(scopes[-1], scope)
        self.assertEqual(get_status(enabled)["state"], "created")

    async def test_sample_zero_context_only_has_no_worker(self):
        async def app(scope, receive, send):
            self.assertEqual(get_context()["request_id"], "opaque")

        wrapper = instrument(
            app,
            protocol="asgi",
            config=LoggerConfig(sample_rate=0, enable_logging_context=True),
        )
        self.addCleanup(shutdown, wrapper)
        await wrapper(
            {
                "type": "http",
                "method": "GET",
                "path": "/",
                "headers": [(b"x-request-id", b"opaque")],
            },
            None,
            None,
        )
        self.assertEqual(get_context(), {})
        self.assertEqual(get_status(wrapper)["state"], "created")

    async def test_cancellation_is_not_swallowed_and_context_resets(self):
        async def app(scope, receive, send):
            raise asyncio.CancelledError()

        wrapper = instrument(
            app,
            protocol="asgi",
            config=LoggerConfig(enable_logging_context=True),
            sink=CallbackSink(lambda e: None),
        )
        self.addCleanup(shutdown, wrapper)
        with self.assertRaises(asyncio.CancelledError):
            await wrapper(
                {"type": "http", "method": "GET", "path": "/", "headers": []},
                None,
                None,
            )
        self.assertEqual(get_context(), {})
