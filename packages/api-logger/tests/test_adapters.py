import asyncio
import io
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


class DiscoveryAndFrameworks(unittest.TestCase):
    def test_missing_id_source_preserves_response_and_next_id(self):
        from contract_fixtures import FrameworkFixture

        for framework in ("flask", "fastapi"):
            with self.subTest(framework=framework):
                fixture = FrameworkFixture(framework)
                try:
                    with patch("api_logger.pipeline.uuid.uuid4", side_effect=OSError):
                        fixture.request()
                        self.assertNotIn("request_id", fixture.event())
                    fixture.request()
                finally:
                    fixture.finish()
                self.assertEqual(len(fixture.events), 2)
                self.assertEqual(len(fixture.events[1]["request_id"]), 32)

    def test_request_recovers_delivery_when_worker_and_maintenance_are_unavailable(self):
        for framework in ("flask", "fastapi"):
            with self.subTest(framework=framework):
                self._check_delivery_recovery(framework)

    def _check_delivery_recovery(self, framework):
        import time

        from contract_fixtures import FrameworkFixture

        attempts = []

        def output(event):
            attempts.append(event["request_id"])
            if len(attempts) == 1:
                raise SystemExit("output interrupted")

        with patch("api_logger.coordinator.register", side_effect=RuntimeError):
            fixture = FrameworkFixture(
                framework, {"recovery_initial_backoff_seconds": 0.01},
                sink=CallbackSink(output),
            )
            self.addCleanup(fixture.finish)
            fixture.request(headers={"X-Request-ID": "first"})
            wait_for(lambda: not fixture.runtime.worker.is_alive())
        wait_for(lambda: time.monotonic() >= fixture.runtime.retry_at)
        fixture.request(headers={"X-Request-ID": "second"})
        wait_for(lambda: fixture.runtime.status()["delivered"] == 1)
        fixture.assert_released(self)
        self.assertEqual(attempts, ["first", "second"])
        self.assertEqual(fixture.runtime.status()["failed"], 1)
        self.assertEqual(fixture.runtime.status()["worker_restarts"], 1)
        fixture.finish()

    def test_metadata_path_preserves_scope_receive_and_response_headers(self):
        scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
        sent = []
        response_headers = [(b"set-cookie", b"a=1"), (b"set-cookie", b"b=2")]

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            sent.append(message)

        async def endpoint(actual_scope, actual_receive, actual_send):
            self.assertIs(actual_scope, scope)
            self.assertIs(actual_receive, receive)
            await actual_send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": response_headers,
                }
            )
            await actual_send({"type": "http.response.body", "body": b"ok"})

        app = instrument(endpoint, protocol="asgi", sink=CallbackSink(lambda e: None))
        self.addCleanup(shutdown, app)
        asyncio.run(app(scope, receive, send))
        self.assertIs(sent[0]["headers"], response_headers)

    def test_flask_factory_and_json_readinto(self):
        from flask import Flask, request

        app = Flask(__name__)
        events = []

        @app.post("/items/<int:item>")
        def endpoint(item):
            self.assertTrue(get_context()["request_id"])
            return request.get_json()

        sink = CallbackSink(events.append)
        config = LoggerConfig(
            capture_request_body=True,
            capture_response_body=True,
            enable_logging_context=True,
        )
        self.assertIs(instrument(app, config=config, sink=sink), app)
        self.assertIs(instrument(app, config=config, sink=sink), app)
        self.addCleanup(shutdown, app)
        with app.test_client() as client:
            response = client.post("/items/123", json={"password": "secret", "ok": 1})
            self.assertEqual(response.json["password"], "secret")
        wait_for(lambda: bool(events))
        self.assertEqual(events[0]["route"], "/items/<int:item>")
        self.assertEqual(events[0]["request_body"]["password"], "***FILTERED***")
        self.assertEqual(get_context(), {})
        with self.assertRaises(ValueError):
            instrument(app, protocol="asgi", config=config, sink=sink)

    def test_fastapi_auto_and_repeated_instrumentation(self):
        from fastapi import FastAPI
        from starlette.testclient import TestClient

        api = FastAPI()
        events = []

        @api.get("/items/{item}")
        def endpoint(item: int):
            return {"ok": item}

        sink = CallbackSink(events.append)
        app = instrument(api, sink=sink)
        self.assertIs(instrument(api, sink=sink), app)
        self.assertIs(instrument(app, sink=sink), app)
        with TestClient(app) as client:
            self.assertEqual(client.get("/items/123").status_code, 200)
        self.assertEqual(events[0]["framework"], "fastapi")
        self.assertEqual(events[0]["route"], "/items/{item}")
        self.assertEqual(get_status(app)["state"], "closed")

    def test_starlette_ambiguous_endpoint_does_not_emit_raw_path(self):
        from starlette.applications import Starlette
        from starlette.responses import JSONResponse
        from starlette.routing import Route
        from starlette.testclient import TestClient

        async def endpoint(request):
            return JSONResponse({"ok": True})

        api = Starlette(
            routes=[Route("/a/{secret}", endpoint), Route("/b/{secret}", endpoint)]
        )
        events = []
        with TestClient(instrument(api, sink=CallbackSink(events.append))) as client:
            client.get("/a/hidden")
        # Newer Starlette supplies scope.route; older releases leave this unknown.
        self.assertIn(events[0]["route"], (None, "/a/{secret}"))
        self.assertNotIn("hidden", str(events))

    def test_default_stdout_and_explicit_bad_sink(self):
        from api_logger.events import EncodedEvent
        from api_logger.sinks import JsonConsoleSink

        output = io.StringIO()
        with patch("sys.stdout", output):
            JsonConsoleSink().emit(EncodedEvent(b'{"ok":1}'))
        self.assertEqual(output.getvalue(), '{"ok":1}\n')
        with self.assertRaises(TypeError):
            instrument(lambda e, s: [], protocol="wsgi", sink=lambda event: None)


class ASGIProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_sequential_lifespans_log_each_sessions_requests(self):
        events = []

        async def app(scope, receive, send):
            if scope["type"] == "lifespan":
                await receive()
                await send({"type": "lifespan.startup.complete"})
                await receive()
                await send({"type": "lifespan.shutdown.complete"})
            else:
                await send({"type": "http.response.start", "status": 200})
                await send({"type": "http.response.body", "body": b"ok"})

        async def send(message):
            pass

        wrapper = instrument(app, protocol="asgi", sink=CallbackSink(events.append))
        self.addCleanup(shutdown, wrapper)

        async def run_session():
            messages = iter(("lifespan.startup", "lifespan.shutdown"))

            async def receive():
                kind = next(messages)
                if kind == "lifespan.shutdown":
                    scope = {"type": "http", "method": "GET", "path": "/"}
                    await wrapper(scope, None, send)
                return {"type": kind}

            await wrapper({"type": "lifespan"}, receive, send)

        for expected in (1, 2):
            await run_session()
            self.assertEqual([e["status_code"] for e in events], [200] * expected)
            self.assertEqual(get_status(wrapper)["state"], "closed")

    async def test_rejected_lifespan_probe_allows_http_logging(self):
        async def receive():
            return {"type": "lifespan.startup"}

        async def send(message):
            pass

        for raises in (True, False):
            with self.subTest(raises=raises):

                async def app(scope, receive, send, *, reject=raises):
                    if scope["type"] == "lifespan":
                        await receive()
                        if reject:
                            raise RuntimeError("lifespan unsupported")
                        return
                    await send({"type": "http.response.start", "status": 200})
                    await send({"type": "http.response.body", "body": b"ok"})

                events = []
                wrapper = instrument(
                    app, protocol="asgi", sink=CallbackSink(events.append)
                )
                self.addCleanup(shutdown, wrapper)
                if raises:
                    with self.assertRaisesRegex(RuntimeError, "lifespan unsupported"):
                        await wrapper({"type": "lifespan"}, receive, send)
                else:
                    await wrapper({"type": "lifespan"}, receive, send)
                self.assertEqual(get_status(wrapper)["state"], "created")
                await wrapper(
                    {"type": "http", "method": "GET", "path": "/"}, receive, send
                )
                shutdown(wrapper)
                self.assertEqual([event["status_code"] for event in events], [200])

    async def test_shutdown_preserves_another_pending_lifespan(self):
        async def app(scope, receive, send):
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})

        async def send(message):
            pass

        wrapper = instrument(app, protocol="asgi")
        self.addCleanup(shutdown, wrapper)
        pending_start = asyncio.Event()
        release_start = asyncio.Event()
        release_shutdown = asyncio.Event()

        async def receive_pending():
            if not pending_start.is_set():
                pending_start.set()
                await release_start.wait()
                return {"type": "lifespan.startup"}
            await release_shutdown.wait()
            return {"type": "lifespan.shutdown"}

        scope = {"type": "lifespan"}
        pending = asyncio.create_task(wrapper(scope, receive_pending, send))
        await pending_start.wait()
        messages = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])

        async def receive_first():
            return next(messages)

        try:
            await wrapper(scope, receive_first, send)
            self.assertEqual(get_status(wrapper)["state"], "running")
        finally:
            release_start.set()
            release_shutdown.set()
            await pending
        self.assertEqual(get_status(wrapper)["state"], "closed")

    async def run_app(self, app, config=None, received=None):
        self.events, self.sent = [], []
        wrapper = instrument(
            app, protocol="asgi", config=config, sink=CallbackSink(self.events.append)
        )
        self.addCleanup(shutdown, wrapper)
        queue = list(received or [{"type": "http.request", "body": b""}])

        async def receive():
            return queue.pop(0)

        async def send(message):
            message = dict(message)
            if "headers" in message:
                message["headers"] = [tuple(pair) for pair in message["headers"]]
            self.sent.append(message)

        await wrapper(
            {"type": "http", "method": "POST", "path": "/", "headers": []},
            receive,
            send,
        )
        return wrapper

    async def test_trailers_and_one_shot_both_levels(self):
        async def app(scope, receive, send):
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "trailers": True,
                    "headers": (
                        iter(pair) for pair in [(b"x-one", b"1"), (b"x-two", b"2")]
                    ),
                }
            )
            await send({"type": "http.response.body", "body": b"ok"})
            self.assertEqual(self.events, [])
            await send(
                {"type": "http.response.trailers", "headers": [(b"x-end", b"3")]}
            )

        await self.run_app(app, LoggerConfig(capture_headers=True, max_header_count=1))
        await asyncio.to_thread(wait_for, lambda: bool(self.events))
        self.assertEqual(self.sent[0]["headers"], [(b"x-one", b"1"), (b"x-two", b"2")])
        self.assertEqual(self.events[0]["response_headers"], [["x-one", "1"]])

    async def test_unconsumed_body_is_never_read(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 204})
            await send({"type": "http.response.body"})

        await self.run_app(app, LoggerConfig(capture_request_body=True))
        await asyncio.to_thread(wait_for, lambda: bool(self.events))
        self.assertEqual(self.events[0]["omitted"]["request_body"], "incomplete")

    async def test_post_response_error_is_diagnostic_and_original_propagates(self):
        error = RuntimeError("do not log this")

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 500})
            await send({"type": "http.response.body", "body": b"error"})
            raise error

        with self.assertRaises(RuntimeError) as raised:
            await self.run_app(app)
        self.assertIs(raised.exception, error)
        await asyncio.to_thread(wait_for, lambda: bool(self.events))
        self.assertEqual(len(self.events), 1)
        self.assertNotIn("do not log this", str(self.events))

    async def test_optimized_transfer_does_not_read_file(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.pathsend", "path": "never-open-this"})

        await self.run_app(app, LoggerConfig(capture_response_body=True))
        await asyncio.to_thread(wait_for, lambda: bool(self.events))
        self.assertEqual(
            self.events[0]["omitted"]["response_body"], "optimized_transfer"
        )


class WSGIProtocol(unittest.TestCase):
    def test_write_and_file_wrapper_identity(self):
        events, writes = [], []

        class File:
            pass

        result = File()

        def app(environ, start_response):
            write = start_response("200 OK", [])
            write(b"one")
            return result

        wrapper = instrument(app, protocol="wsgi", sink=CallbackSink(events.append))
        self.addCleanup(shutdown, wrapper)
        self.assertIs(
            wrapper(
                {"REQUEST_METHOD": "GET", "PATH_INFO": "/", "wsgi.file_wrapper": File},
                lambda *args: writes.append,
            ),
            result,
        )
        wait_for(lambda: bool(events))
        self.assertEqual(events[0]["outcome"], "handoff")
        self.assertEqual(writes, [b"one"])

    def test_interleaved_generator_context(self):
        seen = []

        def app(environ, start_response):
            start_response("200 OK", [])

            def body():
                seen.append(get_context()["request_id"])
                yield b"one"
                seen.append(get_context()["request_id"])
                yield b"two"

            return body()

        wrapper = instrument(
            app,
            protocol="wsgi",
            config=LoggerConfig(enable_logging_context=True),
            sink=CallbackSink(lambda event: None),
        )
        self.addCleanup(shutdown, wrapper)

        def request(identifier):
            return wrapper(
                {
                    "REQUEST_METHOD": "GET",
                    "PATH_INFO": "/",
                    "HTTP_X_REQUEST_ID": identifier,
                },
                lambda *args: lambda data: None,
            )

        first, second = request("one"), request("two")
        next(first)
        next(second)
        next(first)
        next(second)
        first.close()
        second.close()
        self.assertEqual(seen, ["one", "two", "one", "two"])
        self.assertEqual(get_context(), {})
