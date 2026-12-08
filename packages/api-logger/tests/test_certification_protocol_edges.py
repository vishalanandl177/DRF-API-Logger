"""Route discovery and file handoff retain framework and server contracts."""

import io
import unittest

from flask import Flask
from starlette.applications import Starlette
from starlette.routing import Mount, Route
from werkzeug.wsgi import FileWrapper

from api_logger import CallbackSink, LoggerConfig, instrument
from api_logger.context import current
from api_logger.delivery import Runtime
from api_logger.instrumentation import _routes
from api_logger.wsgi import WSGILogger


class ProtocolEdges(unittest.TestCase):
    def test_wsgi_application_exception_preserves_identity_and_restores_context(self):
        events = []
        runtime = Runtime(
            LoggerConfig(enable_logging_context=True), CallbackSink(events.append)
        )
        self.addCleanup(runtime.close)
        failure = RuntimeError("private-application-message")

        def app(environ, start):
            self.assertEqual(current.get()["request_id"], "child")
            raise failure

        token = current.set({"request_id": "parent"})
        try:
            with self.assertRaises(RuntimeError) as caught:
                WSGILogger(app, runtime)(
                    {
                        "REQUEST_METHOD": "GET",
                        "PATH_INFO": "/private",
                        "HTTP_X_REQUEST_ID": "child",
                    },
                    lambda *args: None,
                )
            self.assertIs(caught.exception, failure)
            self.assertEqual(current.get(), {"request_id": "parent"})
        finally:
            current.reset(token)
        runtime.close()
        self.assertEqual(events[0]["outcome"], "application_error")
        self.assertIsNone(events[0]["status_code"])
        self.assertNotIn("private", str(events))

    def test_nested_route_templates_are_joined_and_non_http_routes_are_ignored(self):
        async def endpoint(request):
            return None

        child = Route("/items/{item_id}", endpoint)
        application = Starlette(routes=[Mount("/api", routes=[child])])
        application.routes.append(object())
        routes = _routes(application)
        self.assertEqual(routes[id(child)], "/api/items/{item_id}")
        self.assertEqual(routes[id(endpoint)], "/api/items/{item_id}")
        self.assertNotIn(id(application.routes[-1]), routes)

    def test_detected_framework_rejects_conflict_before_installing_hooks(self):
        application = Flask(__name__)
        original = application.wsgi_app
        for arguments in ({"framework": "fastapi"}, {"protocol": "asgi"}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                instrument(application, **arguments)
        self.assertEqual(application.wsgi_app, original)
        self.assertNotIn("api_logger", application.extensions)

    def test_file_wrapper_identity_and_server_ownership_survive_handoff(self):
        events = []
        runtime = Runtime(
            LoggerConfig(capture_response_body=True), CallbackSink(events.append)
        )
        self.addCleanup(runtime.close)
        stream = io.BytesIO(b"large-file-content")
        wrapped = FileWrapper(stream)

        def app(environ, start):
            start("200 OK", [("Content-Type", "application/octet-stream")])
            return wrapped

        result = WSGILogger(app, runtime)(
            {
                "REQUEST_METHOD": "GET",
                "PATH_INFO": "/file",
                "wsgi.file_wrapper": FileWrapper,
            },
            lambda *args: None,
        )
        self.assertIs(result, wrapped)
        self.assertEqual(stream.tell(), 0)
        self.assertFalse(stream.closed)
        runtime.close()
        self.assertEqual(events[0]["outcome"], "handoff")
        self.assertEqual(events[0]["omitted"]["response_body"], "optimized_transfer")
        self.assertEqual(b"".join(result), b"large-file-content")
        result.close()
        self.assertTrue(stream.closed)

    def test_stopped_worker_does_not_wait_for_new_work(self):
        runtime = Runtime(
            LoggerConfig(), CallbackSink(lambda event: self.fail("unexpected delivery"))
        )
        runtime.close()
        runtime._run(runtime.generation)
        self.assertEqual(runtime.status()["pending_count"], 0)
        self.assertEqual(runtime.status()["state"], "closed")
