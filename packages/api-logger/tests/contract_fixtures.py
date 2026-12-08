"""Real framework fixtures for configuration contracts, never shipped in the wheel."""

import json
from contextlib import ExitStack

from api_logger import CallbackSink, LoggerConfig, get_context, instrument, shutdown
from api_logger.instrumentation import _runtime


class FrameworkFixture:
    def __init__(
        self,
        framework,
        options=None,
        sink=None,
        hook=None,
        instrumented=True,
        integration=None,
    ):
        self.framework = framework
        self.events = []
        self.contexts = []
        self.stack = ExitStack()
        self.hook = hook
        if framework == "flask":
            from flask import Flask, Response, request

            app = Flask(__name__)

            @app.route("/echo/<int:item>", methods=["GET", "POST", "PUT"])
            def endpoint(item):
                body = request.get_data()
                self.contexts.append(get_context())
                if self.hook:
                    self.hook(self)
                return Response(
                    body or b'{"ok":1}',
                    status=201,
                    content_type="application/json",
                    headers={"X-Visible": "kept", "Set-Cookie": "sessionid=fixture"},
                )
        else:
            from fastapi import FastAPI, Request
            from starlette.responses import Response

            app = FastAPI()

            async def endpoint(request: Request):
                body = await request.body()
                self.contexts.append(get_context())
                if self.hook:
                    self.hook(self)
                return Response(
                    body or b'{"ok":1}',
                    status_code=201,
                    media_type="application/json",
                    headers={"X-Visible": "kept", "Set-Cookie": "sessionid=fixture"},
                )

            app.add_api_route("/echo/{item}", endpoint, methods=["GET", "POST", "PUT"])
        self.original = app
        self.config = LoggerConfig(**(options or {}))
        self.sink = sink if sink is not None else CallbackSink(self.events.append)
        self.app = (
            instrument(
                app,
                **(
                    {"config": self.config, "sink": self.sink}
                    if integration is None
                    else integration
                ),
            )
            if instrumented
            else app
        )
        self.runtime = _runtime(self.app) if instrumented else None
        if instrumented:
            self.stack.callback(shutdown, self.app)
        if framework == "flask":
            self.client = self.stack.enter_context(self.app.test_client())
        else:
            from starlette.testclient import TestClient

            self.client = self.stack.enter_context(TestClient(self.app))

    def request(self, body=b'{"ok":1}', path="/echo/1", method="POST", headers=None):
        headers = {"Content-Type": "application/json", **(headers or {})}
        if self.framework == "flask":
            response = self.client.open(path, method=method, data=body, headers=headers)
            actual = response.data
        else:
            response = self.client.request(method, path, content=body, headers=headers)
            actual = response.content
        if response.status_code != 201 or actual != (body or b'{"ok":1}'):
            raise AssertionError("logger changed application response")
        if response.headers.get("X-Visible") != "kept":
            raise AssertionError("logger changed application headers")
        return response

    def finish(self):
        self.stack.close()

    def event(self):
        from test_core import wait_for

        wait_for(lambda: bool(self.events))
        return self.events[-1]

    def assert_released(self, testcase):
        from test_core import wait_for

        wait_for(lambda: self.runtime.status()["pending_count"] == 0)
        status = self.runtime.status()
        testcase.assertEqual(status["pending_bytes"], 0)
        testcase.assertEqual(status["capture_bytes"], 0)
        testcase.assertEqual(status["capture_buffers"], 0)


def json_body(value):
    return json.dumps(value, separators=(",", ":")).encode()
