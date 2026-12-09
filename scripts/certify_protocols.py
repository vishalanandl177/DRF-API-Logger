"""Disposable loopback protocol certification with external process deadlines."""

import argparse
import asyncio
import http.client
import io
import json
import os
import platform
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = b"certification-file\n" * 2048


def append(path, value):
    with open(path, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, default=str) + "\n")


def child(kind, port, output):
    from api_logger import CallbackSink, LoggerConfig, get_status, instrument, shutdown

    children = []
    native = kind.startswith("django")
    asgi = kind in ("fastapi", "django-asgi")

    def emitted(event):
        append(output, {"pid": os.getpid(), "event": event})

    def chunks():
        try:
            for _ in range(10):
                yield b"data: sample\n\n"
                time.sleep(0.01)
        finally:
            append(output, {"stream_closed": True, "pid": os.getpid()})

    async def async_chunks():
        try:
            for _ in range(10):
                yield b"data: sample\n\n"
                await asyncio.sleep(0.01)
        finally:
            append(output, {"stream_closed": True, "pid": os.getpid()})

    if native:
        from django.conf import settings

        settings.configure(
            SECRET_KEY="certification",
            ROOT_URLCONF=__name__,
            ALLOWED_HOSTS=["127.0.0.1"],
            INSTALLED_APPS=["rest_framework", "drf_api_logger"],
            MIDDLEWARE=[
                "drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware"
            ],
            DRF_API_LOGGER_DATABASE=False,
            DRF_API_LOGGER_SIGNAL=True,
            REST_FRAMEWORK={
                "DEFAULT_AUTHENTICATION_CLASSES": [],
                "UNAUTHENTICATED_USER": None,
            },
        )
        import django

        django.setup()
        from django.http import FileResponse, JsonResponse, StreamingHttpResponse
        from django.urls import path
        from rest_framework.response import Response
        from rest_framework.views import APIView

        from drf_api_logger import API_LOGGER_SIGNAL

        class Echo(APIView):
            def post(self, request):
                return Response(request.data)

        def stream(request):
            return StreamingHttpResponse(
                async_chunks() if asgi else chunks(), content_type="text/event-stream"
            )

        def file(request):
            return FileResponse(
                io.BytesIO(FILE), content_type="application/octet-stream"
            )

        def health(request):
            return JsonResponse({"pid": os.getpid()})

        def error(request):
            raise RuntimeError("synthetic application failure")

        globals()["urlpatterns"] = [
            path("echo", Echo.as_view()),
            path("stream", stream),
            path("file", file),
            path("health", health),
            path("error", error),
        ]
        API_LOGGER_SIGNAL.listen += lambda **event: emitted(event)
        if asgi:
            from django.core.asgi import get_asgi_application

            app = get_asgi_application()
        else:
            from django.core.wsgi import get_wsgi_application

            app = get_wsgi_application()
        assert instrument(app) is app
    elif asgi:
        from fastapi import FastAPI, Request
        from starlette.background import BackgroundTask
        from starlette.responses import FileResponse, Response, StreamingResponse

        app = FastAPI()

        @app.post("/echo")
        async def echo(request: Request):
            return Response(await request.body(), media_type="application/json")

        @app.get("/stream")
        async def stream():
            return StreamingResponse(async_chunks(), media_type="text/event-stream")

        @app.get("/file")
        async def file():
            filename = Path(output).with_name("fixture.bin")
            filename.write_bytes(FILE)
            return FileResponse(filename, media_type="application/octet-stream")

        @app.get("/health")
        async def health():
            return {"pid": os.getpid()}

        @app.get("/error")
        async def error():
            raise RuntimeError("synthetic application failure")

        @app.get("/background")
        async def background():
            def fail():
                raise RuntimeError("synthetic background failure")

            return Response(b"complete", background=BackgroundTask(fail))
    else:
        from flask import Flask, Response, request

        app = Flask(__name__)

        @app.post("/echo")
        def echo():
            return request.get_json()

        @app.get("/stream")
        def stream():
            return Response(chunks(), content_type="text/event-stream")

        @app.get("/file")
        def file():
            return Response(FILE, content_type="application/octet-stream")

        @app.get("/health")
        def health():
            if kind == "multiprocess":
                time.sleep(0.02)
            return {"pid": os.getpid()}

        @app.get("/error")
        def error():
            raise RuntimeError("synthetic application failure")

    if not native:
        app = instrument(
            app,
            config=LoggerConfig(capture_request_body=True, capture_response_body=True),
            sink=CallbackSink(emitted),
        )
    try:
        if asgi:
            import uvicorn

            class Server(uvicorn.Server):
                @contextmanager
                def capture_signals(self):
                    previous = signal.signal(signal.SIGTERM, self.handle_exit)
                    try:
                        yield
                    finally:
                        signal.signal(signal.SIGTERM, previous)

            async def controlled(scope, receive, send):
                if scope["type"] == "http" and scope["path"] == "/_cert/stop":
                    await send(
                        {"type": "http.response.start", "status": 200, "headers": []}
                    )
                    await send({"type": "http.response.body", "body": b"ok"})
                    server.should_exit = True
                else:
                    await app(scope, receive, send)

            server = Server(
                uvicorn.Config(
                    controlled,
                    host="127.0.0.1",
                    port=port,
                    log_level="critical",
                    timeout_graceful_shutdown=2,
                )
            )
            server.run()
        else:
            from wsgiref.simple_server import WSGIRequestHandler, make_server

            class QuietHandler(WSGIRequestHandler):
                def log_message(self, *args):
                    pass

            def controlled(environ, start_response):
                if environ["PATH_INFO"] == "/_cert/stop":
                    start_response("200 OK", [("Content-Length", "2")])
                    threading.Timer(0.05, server.shutdown).start()
                    return [b"ok"]
                return app(environ, start_response)

            server = make_server(
                "127.0.0.1", port, controlled, handler_class=QuietHandler
            )

            def stop(*args):
                threading.Thread(target=server.shutdown, daemon=True).start()

            signal.signal(signal.SIGTERM, stop)
            if kind == "multiprocess":
                # Both forked workers own the same listening socket and inherit
                # instrumentation. Runtime process reset must keep queues isolated.
                # Bound accept after another worker wins the readiness race.
                server.socket.settimeout(0.2)
                for _ in range(2):
                    pid = os.fork()
                    if pid == 0:
                        children.clear()
                        server.serve_forever(poll_interval=0.05)
                        server.server_close()
                        shutdown(app)
                        append(
                            output,
                            {"child_closed": os.getpid(), "status": get_status(app)},
                        )
                        os._exit(0)
                    children.append(pid)
                stopped = threading.Event()
                signal.signal(signal.SIGTERM, lambda *args: stopped.set())
                stopped.wait(30)
                for pid in children:
                    os.kill(pid, signal.SIGTERM)
                for pid in children:
                    os.waitpid(pid, 0)
            else:
                server.serve_forever(poll_interval=0.05)
            server.server_close()
    finally:
        if not native:
            shutdown(app)
        append(output, {"shutdown": get_status(app)})


def request(port, path, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(
            "POST" if body else "GET",
            path,
            body=body,
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def scenario(kind):
    with tempfile.TemporaryDirectory(prefix="logger-protocol-") as directory:
        output = Path(directory) / "events.jsonl"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        with (Path(directory) / "stderr.txt").open("wb") as stderr:
            process = subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--child",
                    kind,
                    "--port",
                    str(port),
                    "--output",
                    str(output),
                ],
                stdout=subprocess.DEVNULL,
                stderr=stderr,
            )
            checks = []
            try:
                deadline = time.monotonic() + 15
                while True:
                    if process.poll() is not None:
                        raise RuntimeError("server exited before readiness")
                    try:
                        assert request(port, "/health")[0] == 200
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise
                        time.sleep(0.02)
                payload = b'{"password":"protocol-secret","visible":1}'
                status, body = request(port, "/echo", payload)
                assert status == 200 and json.loads(body) == json.loads(payload)
                checks.append("request_body_and_response_unchanged")
                assert request(port, "/file") == (200, FILE)
                checks.append("file_transfer")
                assert request(port, "/stream") == (200, b"data: sample\n\n" * 10)
                checks.append("stream_and_sse")
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request("GET", "/stream")
                response = connection.getresponse()
                assert response.read(1) == b"d"
                connection.close()
                response.close()
                assert request(port, "/health")[0] == 200
                checks.append("disconnect_preserves_application")
                assert request(port, "/error")[0] == 500
                assert request(port, "/health")[0] == 200
                checks.append("application_error_propagates")
                assert request(port, "/unknown")[0] == 404
                assert request(port, "/echo")[0] == 405
                checks.append("unmatched_and_method_rejected_routes")
                if kind == "fastapi":
                    assert request(port, "/background") == (200, b"complete")
                    assert request(port, "/health")[0] == 200
                    checks.append("background_error_after_completion")
                if kind == "multiprocess":
                    with ThreadPoolExecutor(max_workers=8) as pool:
                        pids = set(
                            pool.map(
                                lambda _: json.loads(request(port, "/health")[1])[
                                    "pid"
                                ],
                                range(40),
                            )
                        )
                    assert len(pids) == 2, pids
                    checks.append("two_forked_workers_served_requests")
                time.sleep(0.15)
                # Exercise orderly server shutdown on both OSes. The forked
                # process owner additionally handles real POSIX SIGTERM.
                if kind == "multiprocess":
                    process.terminate()
                else:
                    assert request(port, "/_cert/stop") == (200, b"ok")
                process.wait(8)
                rows = [json.loads(line) for line in output.read_text().splitlines()]
                events = [row["event"] for row in rows if "event" in row]
                assert events and "protocol-secret" not in json.dumps(events)
                assert any(
                    "password" in json.dumps(e) and "***FILTERED***" in json.dumps(e)
                    for e in events
                )
                checks.append("masked_output")
                closed = [row["shutdown"] for row in rows if "shutdown" in row]
                assert closed and (
                    closed[-1].get("native") or closed[-1]["state"] == "closed"
                )
                if kind.startswith("django"):
                    assert closed[-1]["framework"] == "django" and closed[-1]["native"]
                else:
                    expected = "flask" if kind == "multiprocess" else kind
                    assert all(event["framework"] == expected for event in events)
                    assert closed[-1]["pending_bytes"] == 0
                    assert closed[-1]["capture_bytes"] == 0
                    assert closed[-1]["capture_buffers"] == 0
                checks.append("automatic_framework_detection")
                if kind == "fastapi":
                    completed = [
                        event for event in events if event.get("route") == "/background"
                    ]
                    assert len(completed) == 1 and completed[0]["outcome"] == "complete"
                    assert (
                        closed[-1]["diagnostics"].get(
                            "post_response_application_error", 0
                        )
                        >= 1
                    )
                if kind == "multiprocess":
                    child_rows = [row for row in rows if "child_closed" in row]
                    assert {row["child_closed"] for row in child_rows} == pids
                    assert all(
                        row["status"]["state"] == "closed"
                        and row["status"]["pending_count"] == 0
                        and row["status"]["delivered"] > 0
                        for row in child_rows
                    )
                checks.append("graceful_process_shutdown")
                return {
                    "kind": kind,
                    "status": "passed",
                    "checks": checks,
                    "events": len(events),
                }
            except Exception as error:
                stderr.flush()
                detail = (Path(directory) / "stderr.txt").read_text(errors="replace")[
                    -3000:
                ]
                raise RuntimeError(
                    {
                        "completed": checks,
                        "traceback": traceback.format_exc(),
                        "server_stderr": detail,
                    }
                ) from error
            finally:
                import psutil

                try:
                    descendants = psutil.Process(process.pid).children(recursive=True)
                except psutil.NoSuchProcess:
                    descendants = []
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(3)
                for descendant in descendants:
                    try:
                        descendant.terminate()
                    except psutil.NoSuchProcess:
                        pass
                _, alive = psutil.wait_procs(descendants, timeout=3)
                for descendant in alive:
                    descendant.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child")
    parser.add_argument("--port", type=int)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.child:
        child(args.child, args.port, args.output)
        return
    sys.path.insert(0, str(ROOT))
    from verification.provenance import hashes

    report = {
        **hashes(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "scenarios": [],
    }
    for kind in (
        "django-wsgi",
        "django-asgi",
        "flask",
        "fastapi",
        *(("multiprocess",) if hasattr(os, "fork") else ()),
    ):
        try:
            row = scenario(kind)
        except Exception as error:  # noqa: BLE001 - record each failed certification scenario
            row = {"kind": kind, "status": "failed", "error": repr(error)}
        report["scenarios"].append(row)
        Path(args.output).write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(row), flush=True)
    report["passed"] = all(row["status"] == "passed" for row in report["scenarios"])
    Path(args.output).write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
