"""Synthetic child-process server used by actual HTTP protocol tests."""

import io
import sys
from pathlib import Path

from api_logger import LoggerConfig, instrument


class FileSink:
    def __init__(self, path):
        self.path = path

    def emit(self, event):
        with open(self.path, "ab") as output:
            output.write(event.data + b"\n")


def main(mode, port, output):
    config = LoggerConfig(
        capture_request_body=True, capture_response_body=True, capture_headers=True
    )
    sink = FileSink(output)
    if mode in ("flask", "flask-stream"):
        from flask import Flask, Response, request
        from waitress import serve

        app = Flask(__name__)

        @app.post("/echo")
        def echo():
            return request.get_json()

        @app.get("/stream")
        def stream():
            def chunks():
                yield b"data: first\n\n"
                yield b"data: second\n\n"

            response = Response(chunks(), mimetype="text/event-stream")

            @response.call_on_close
            def closed():
                with Path(output).with_suffix(".closed").open("ab") as marker:
                    marker.write(b"closed\n")

            return response

        serve(
            instrument(
                app,
                config=LoggerConfig() if mode == "flask-stream" else config,
                sink=sink,
            ),
            host="127.0.0.1",
            port=int(port),
            threads=1,
        )
    elif mode == "wsgi":
        from waitress import serve

        def app(environ, start_response):
            start_response("200 OK", [("Content-Type", "application/octet-stream")])
            return environ["wsgi.file_wrapper"](
                io.BytesIO(b"synthetic file bytes"), 8192
            )

        serve(
            instrument(app, protocol="wsgi", config=config, sink=sink),
            host="127.0.0.1",
            port=int(port),
            threads=1,
        )
    else:
        import uvicorn

        async def app(scope, receive, send):
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"set-cookie", b"one=secret"),
                        (b"set-cookie", b"two=secret"),
                    ],
                }
            )
            await send(
                {"type": "http.response.body", "body": b'{"token":', "more_body": True}
            )
            await send({"type": "http.response.body", "body": b'"secret"}'})

        uvicorn.run(
            instrument(app, protocol="asgi", config=config, sink=sink),
            host="127.0.0.1",
            port=int(port),
            lifespan="off",
            log_level="critical",
        )


if __name__ == "__main__":
    main(*sys.argv[1:])
