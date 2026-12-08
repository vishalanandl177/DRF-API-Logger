import asyncio
import io
import json
import logging
import threading
import time
import unittest
from unittest.mock import patch

from api_logger import LoggerConfig, get_status, instrument, shutdown
from api_logger.delivery import Runtime
from api_logger.sinks import CallbackSink


def wait_for(predicate, timeout=2):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= end:
            raise AssertionError("condition did not become true")
        time.sleep(0.005)


class ConfigurationTests(unittest.TestCase):
    def test_strict_types_and_bounds(self):
        for name, value in [
            ("enabled", "False"),
            ("queue_capacity", True),
            ("sample_rate", float("nan")),
            ("sample_rate", 2),
            ("max_request_body_bytes", -1),
            ("queue_max_bytes", 1),
            ("enable_logging_context", True),
            ("methods", ["bad method"]),
            ("status_codes", [True]),
            ("policy_callback", lambda: None),
        ]:
            with self.subTest(name=name), self.assertRaises((ValueError, TypeError)):
                LoggerConfig(
                    **{
                        name: value,
                        **(
                            {"enable_correlation": False}
                            if name == "enable_logging_context"
                            else {}
                        ),
                    }
                )

    def test_policy_validation_and_copy(self):
        policy = {"default": {"headers": False}, "rules": []}
        config = LoggerConfig(policy=policy)
        policy["default"]["headers"] = True
        self.assertFalse(config.policy["default"]["headers"])
        for policy in [
            {"rules": [{"match": {"methd": "GET"}}]},
            {"default": {"log": "False"}},
        ]:
            with self.assertRaises((ValueError, TypeError)):
                LoggerConfig(policy=policy)

    def test_no_implicit_framework(self):
        with self.assertRaises(ValueError):
            instrument(lambda *args: None)


class RuntimeTests(unittest.TestCase):
    def test_python_logger_sink_preserves_encoded_json_and_logger_configuration(self):
        from api_logger.events import EncodedEvent
        from api_logger.sinks import PythonLoggerSink

        stream = io.StringIO()
        logger = logging.Logger("isolated-test", logging.INFO)
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        sink = PythonLoggerSink(logger)
        sink.emit(EncodedEvent(b'{"schema_version":1,"message":"value"}'))
        self.assertEqual(stream.getvalue(), '{"schema_version":1,"message":"value"}\n')
        self.assertEqual(logger.handlers, [handler])
        self.assertEqual(logger.level, logging.INFO)
        with self.assertRaises(TypeError):
            PythonLoggerSink("not a logger")

    def test_failure_discards_queued_events_without_replay(self):
        entered, release = threading.Event(), threading.Event()
        attempts = []

        def sink(event):
            attempts.append(event["number"])
            if len(attempts) == 1:
                entered.set()
                release.wait(2)
            else:
                raise ValueError("private failure")

        runtime = Runtime(LoggerConfig(), CallbackSink(sink))
        self.addCleanup(runtime.close)
        self.addCleanup(release.set)
        runtime.emit({"number": 0})
        self.assertTrue(entered.wait(1))
        for number in range(1, 4):
            self.assertTrue(runtime.emit({"number": number}))
        release.set()
        wait_for(lambda: runtime.status()["pending_count"] == 0)
        status = runtime.status()
        self.assertEqual(attempts, [0, 1])
        self.assertEqual(
            (status["delivered"], status["failed"], status["dropped"]), (1, 1, 2)
        )
        self.assertEqual(status["pending_bytes"], 0)
        self.assertEqual(status["circuit"], "open")

    def test_count_and_byte_budget_include_inflight(self):
        entered, release = threading.Event(), threading.Event()

        def block(event):
            entered.set()
            release.wait(2)

        runtime = Runtime(LoggerConfig(queue_capacity=1), CallbackSink(block))
        self.addCleanup(runtime.close)
        self.addCleanup(release.set)
        self.assertTrue(runtime.emit({"schema_version": 1}))
        self.assertTrue(entered.wait(1))
        self.assertFalse(runtime.emit({"schema_version": 1}))
        self.assertEqual(runtime.status()["pending_count"], 1)
        self.assertGreater(runtime.status()["pending_bytes"], 0)
        release.set()
        wait_for(lambda: runtime.status()["pending_count"] == 0)

    def test_failure_recovers_without_replay(self):
        events = []

        def flaky(event):
            events.append(event["number"])
            if len(events) == 1:
                raise ValueError("never disclose me")

        runtime = Runtime(
            LoggerConfig(
                recovery_initial_backoff_seconds=0.01, recovery_max_backoff_seconds=0.01
            ),
            CallbackSink(flaky),
        )
        self.addCleanup(runtime.close)
        runtime.emit({"number": 1})
        wait_for(lambda: runtime.status()["failed"] == 1)
        time.sleep(0.03)
        self.assertTrue(runtime.emit({"number": 2}))
        wait_for(lambda: runtime.status()["delivered"] == 1)
        self.assertEqual(events, [1, 2])
        self.assertEqual(runtime.status()["circuit"], "healthy")

    def test_close_is_bounded_for_stuck_sink(self):
        entered, release = threading.Event(), threading.Event()

        def block(event):
            entered.set()
            release.wait(2)

        runtime = Runtime(LoggerConfig(flush_timeout_seconds=0.01), CallbackSink(block))
        self.addCleanup(release.set)
        runtime.emit({"number": 1})
        self.assertTrue(entered.wait(1))
        start = time.monotonic()
        runtime.close()
        self.assertLess(time.monotonic() - start, 0.2)
        self.assertFalse(runtime.emit({"number": 2}))
        self.assertTrue(runtime.status()["worker_alive"])


class ASGITests(unittest.IsolatedAsyncioTestCase):
    async def invoke(
        self, application, config=None, body=b'{"password":"secret","ok":1}'
    ):
        self.events = []
        app = instrument(
            application,
            protocol="asgi",
            config=config,
            sink=CallbackSink(self.events.append),
        )
        self.addCleanup(shutdown, app)
        messages = [{"type": "http.request", "body": body}]
        sent = []
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/private/123",
            "headers": [(b"content-type", b"application/json")],
            "query_string": b"token=secret&ok=1",
        }

        async def receive():
            return messages.pop(0)

        async def send(message):
            sent.append(message.copy())

        await app(scope, receive, send)
        return app, sent

    async def test_capture_masking_and_completion_before_background(self):
        async def application(scope, receive, send):
            message = await receive()
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send({"type": "http.response.body", "body": message["body"]})
            for _ in range(100):
                if self.events:
                    break
                await asyncio.sleep(0.005)
            self.assertTrue(self.events)

        _app, sent = await self.invoke(
            application,
            LoggerConfig(
                capture_request_body=True,
                capture_response_body=True,
                capture_query=True,
            ),
        )
        event = self.events[0]
        self.assertEqual(event["request_body"]["password"], "***FILTERED***")
        self.assertEqual(event["response_body"]["ok"], 1)
        self.assertNotIn("secret", json.dumps(event))
        self.assertNotIn("/private/123", json.dumps(event))
        self.assertEqual(sent[-1]["body"], b'{"password":"secret","ok":1}')

    async def test_disabled_has_no_work(self):
        async def application(scope, receive, send):
            self.assertEqual(scope["type"], "http")

        with patch(
            "api_logger.delivery.Runtime.start", side_effect=AssertionError("started")
        ):
            app, _ = await self.invoke(application, LoggerConfig(enabled=False))
        self.assertEqual(get_status(app)["state"], "created")
        self.assertEqual(self.events, [])

    async def test_application_exception_propagates(self):
        error = ValueError("private")

        async def application(scope, receive, send):
            raise error

        with self.assertRaises(ValueError) as raised:
            await self.invoke(application)
        self.assertIs(raised.exception, error)


class WSGITests(unittest.TestCase):
    def test_input_readinto_and_close(self):
        events = []
        closed = []

        class Output:
            def __iter__(self):
                yield b'{"ok":1}'

            def close(self):
                closed.append(True)

        def application(environ, start_response):
            buf = bytearray(100)
            size = environ["wsgi.input"].readinto(buf)
            self.assertEqual(bytes(buf[:size]), b'{"password":"secret"}')
            start_response("200 OK", [("Content-Type", "application/json")])
            return Output()

        app = instrument(
            application,
            protocol="wsgi",
            config=LoggerConfig(capture_request_body=True),
            sink=CallbackSink(events.append),
        )
        self.addCleanup(shutdown, app)
        environ = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/",
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": "21",
            "wsgi.input": io.BytesIO(b'{"password":"secret"}'),
        }
        result = app(environ, lambda status, headers, exc_info=None: lambda data: None)
        self.assertEqual(list(result), [b'{"ok":1}'])
        result.close()
        wait_for(lambda: bool(events))
        self.assertEqual(events[0]["request_body"]["password"], "***FILTERED***")
        self.assertEqual(closed, [True])
