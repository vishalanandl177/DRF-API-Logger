"""Error, retention and protocol boundaries required by full certification."""

import asyncio
import io
import math
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from api_logger import CallbackSink, LoggerConfig, instrument, shutdown
from api_logger.asgi import ASGILogger
from api_logger.capture import DISABLED, Buffer, Retained
from api_logger.delivery import Runtime
from api_logger.events import EncodedEvent
from api_logger.masking import mask
from api_logger.pipeline import RequestState
from api_logger.sinks import JsonConsoleSink, PythonLoggerSink
from api_logger.wsgi import Input, Output, WSGILogger


class CertificationFailures(unittest.TestCase):
    def runtime(self, **options):
        self.events = []
        runtime = Runtime(LoggerConfig(**options), CallbackSink(self.events.append))
        self.addCleanup(runtime.close)
        runtime.start()
        return runtime

    def test_rejected_configuration_and_compiled_policy_round_trip(self):
        for option in (
            {"recovery_initial_backoff_seconds": 2, "recovery_max_backoff_seconds": 1},
            {"exclude_paths": ["relative"]},
            {"request_id_headers": ["invalid header"]},
            {"policy": {"rules": [{"unexpected": True}]}},
            {"policy": {"rules": [{"match": {"method": ["GET"] * 129}}]}},
        ):
            with self.subTest(option=option), self.assertRaises(ValueError):
                LoggerConfig(**option)
        config = LoggerConfig(
            policy={"rules": [{"match": {"method": "POST"}, "set": {"log": False}}]}
        )
        self.assertEqual(replace(config), config)
        with self.assertRaises(ValueError):
            mask({"value": math.inf}, frozenset())

    def test_retained_reference_limits_and_close_release(self):
        runtime = self.runtime(capture_budget_bytes=8, capture_max_buffers=1)
        first = Retained(runtime, b"1234", 4)
        second = Retained(runtime, b"a", 1)
        oversized = Retained(runtime, b"too-large", 9)
        self.assertEqual(second.claim(), (None, "buffer_limit"))
        self.assertEqual(oversized.claim(), (None, "capture_budget"))
        self.assertEqual(runtime.status()["capture_bytes"], 4)
        first.release()
        runtime.close()
        closed = Retained(runtime, b"secret", 6)
        self.assertEqual(closed.claim(), (None, "closed"))
        self.assertEqual(runtime.status()["capture_bytes"], 0)
        self.assertEqual(
            DISABLED.parse("application/json", "", frozenset()), (None, "disabled")
        )

    def test_buffer_close_and_encoded_or_non_json_content(self):
        runtime = self.runtime()
        for content_type, encoding in (
            ("text/plain", ""),
            ("application/json", "gzip"),
        ):
            buffer = Buffer(runtime, 16, True)
            buffer.observe(b'{"ok":1}', True)
            self.assertEqual(
                buffer.parse(content_type, encoding, frozenset()),
                (None, "unsupported_content"),
            )
            buffer.release()
        buffer = Buffer(runtime, 16, True)
        runtime.close()
        buffer.observe(b"private", True)
        self.assertEqual(buffer.reason, "closed")
        self.assertEqual(runtime.status()["capture_bytes"], 0)

    def test_repeated_response_start_releases_previous_headers(self):
        runtime = self.runtime(capture_headers=True)
        state = RequestState(runtime, "asgi", "GET", "/", [])
        state.response_headers = [("x-value", "previous")]
        old = state.response_header_capture
        state.response_headers = [("x-value", "current")]
        self.assertEqual(old.size, 0)
        self.assertNotIn(id(old), runtime.buffers)
        state.finish()
        runtime.close()
        self.assertEqual(self.events[0]["response_headers"], [["x-value", "current"]])
        self.assertEqual(runtime.status()["capture_bytes"], 0)

    def test_processing_failure_releases_ticket_and_capture(self):
        runtime = self.runtime(capture_request_body=True)
        state = RequestState(
            runtime, "asgi", "POST", "/", [("content-type", "application/json")]
        )
        state.request.observe(b'{"password":"secret"}', True)
        with patch.object(runtime, "emit", side_effect=RuntimeError("private")):
            state.finish()
        status = runtime.status()
        self.assertEqual(status["pending_count"], 0)
        self.assertEqual(status["pending_bytes"], 0)
        self.assertEqual(status["capture_bytes"], 0)
        self.assertEqual(status["dropped"], 1)
        self.assertEqual(status["diagnostics"], {"processing_error": 1})

    def test_stale_generation_reservation_cannot_publish(self):
        runtime = self.runtime()
        ticket = runtime.reserve()
        with runtime.lock:
            runtime.generation += 1
        self.assertFalse(runtime.emit({"private": "value"}, ticket))
        self.assertEqual(runtime.status()["unflushed"], 1)
        self.assertEqual(runtime.status()["pending_bytes"], 0)
        self.assertEqual(self.events, [])

    def test_wsgi_iteration_and_close_errors_preserve_exception_and_context(self):
        for completed in (False, True):
            runtime = self.runtime(enable_logging_context=True)
            state = RequestState(runtime, "wsgi", "GET", "/", [])
            failure = RuntimeError("application")

            class Broken:
                def __init__(self, completed, failure):
                    self.completed, self.failure = completed, failure

                def __iter__(self):
                    if self.completed:
                        return iter([b"ok"])
                    return self

                def __next__(self):
                    raise self.failure

                def close(self):
                    raise self.failure

            output = Output(Broken(completed, failure), state)
            if completed:
                self.assertEqual(list(output), [b"ok"])
            else:
                with self.assertRaises(RuntimeError) as caught:
                    next(output)
                self.assertIs(caught.exception, failure)
            with self.assertRaises(RuntimeError) as caught:
                output.close()
            self.assertIs(caught.exception, failure)
            output.close()
            runtime.close()
            self.assertEqual(len(self.events), 1)
            self.assertEqual(
                self.events[0]["outcome"],
                "complete" if completed else "application_error",
            )
            self.assertEqual(
                runtime.status()["diagnostics"]["post_response_application_error"], 1
            )

    def test_wsgi_close_failure_before_iteration_is_logged_once(self):
        runtime = self.runtime()
        state = RequestState(runtime, "wsgi", "GET", "/", [])
        failure = RuntimeError("close")

        class Response:
            def __iter__(self):
                return iter([b"not consumed"])

            def close(self):
                raise failure

        output = Output(Response(), state)
        with self.assertRaises(RuntimeError) as caught:
            output.close()
        self.assertIs(caught.exception, failure)
        runtime.close()
        self.assertEqual(
            [event["outcome"] for event in self.events], ["application_error"]
        )

    def test_readall_records_exact_content_and_passthrough_is_untouched(self):
        runtime = self.runtime()
        buffer = Buffer(runtime, 10, True)
        stream = SimpleNamespace(readall=lambda: b"hello")
        self.assertEqual(Input(stream, buffer, None).readall(), b"hello")
        self.assertEqual(bytes(buffer.data), b"hello")
        self.assertTrue(buffer.complete)
        buffer.release()
        disabled = Runtime(
            LoggerConfig(enabled=False), CallbackSink(lambda event: None)
        )

        def app(environ, start):
            return environ

        wrapper = WSGILogger(app, disabled)
        environ = {}
        self.assertIs(wrapper(environ, None), environ)
        self.assertEqual(disabled.state, "created")

    def test_asgi_one_shot_headers_disconnect_and_endpoint_route(self):
        runtime = self.runtime(capture_request_body=True, generate_request_id=False)
        original = [(b"x-request-id", b"opaque"), (b"x-other", b"value")]

        async def endpoint(scope, receive, send):
            self.assertEqual(list(scope["headers"]), original)
            scope["endpoint"] = endpoint
            self.assertEqual((await receive())["type"], "http.disconnect")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            pass

        wrapper = ASGILogger(endpoint, runtime, routes={id(endpoint): "/known"})
        asyncio.run(
            wrapper(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/",
                    "headers": iter(original),
                },
                receive,
                send,
            )
        )
        runtime.close()
        self.assertEqual(self.events[0]["route"], "/known")
        self.assertEqual(self.events[0]["request_id"], "opaque")
        self.assertEqual(self.events[0]["omitted"]["request_body"], "disconnect")

    def test_binary_console_and_async_callback_result(self):
        stream = SimpleNamespace(buffer=io.BytesIO())
        with patch("sys.stdout", stream):
            JsonConsoleSink().emit(EncodedEvent(b'{"ok":1}'))
        self.assertEqual(stream.buffer.getvalue(), b'{"ok":1}\n')
        import logging

        with self.assertRaises(TypeError):
            PythonLoggerSink(logging.getLogger("certification"), "INFO")

        async def callback():
            return None

        coroutine = callback()
        sink = CallbackSink(lambda event: coroutine)
        with self.assertRaises(TypeError):
            sink.emit(EncodedEvent(b"{}"))
        self.assertIsNone(coroutine.cr_frame)

    def test_explicit_protocol_conflicts_and_non_callable_are_rejected(self):
        for options in (
            {"framework": "asgi", "protocol": "wsgi"},
            {"framework": "flask"},
        ):
            with self.assertRaises(ValueError):
                instrument(lambda *args: None, **options)
        with self.assertRaises(TypeError):
            instrument(object(), protocol="wsgi")
        app = instrument(
            lambda *args: [], framework="wsgi", sink=CallbackSink(lambda event: None)
        )
        self.addCleanup(shutdown, app)
        with self.assertRaises(ValueError):
            instrument(app, framework="flask", sink=app._sink_argument)
