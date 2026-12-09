"""Local synthetic HTTP benchmarks for native DRF and universal Flask/FastAPI.

No production service is contacted. Servers bind loopback and use temporary SQLite
files. Output faults are injected only into these disposable benchmark processes.
"""

import argparse
import asyncio
import hashlib
import http.client
import importlib.metadata
import json
import logging
import os
import platform
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Needed when executing the script rather than importing the installed native app.
sys.path.insert(0, str(ROOT))
SECRET = "BENCH_ONLY_SECRET"
PAYLOAD = {"password": SECRET, "items": list(range(10)), "padding": ""}
PAYLOAD["padding"] = "x" * (
    1024 - len(json.dumps(PAYLOAD, separators=(",", ":")).encode())
)
BODY = json.dumps(PAYLOAD, separators=(",", ":")).encode()
TINY = {"ok": True, "item_id": 42}


def percentile(values, fraction):
    ordered = sorted(values)
    return (
        ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]
        if ordered
        else None
    )


class Probe:
    def __init__(self):
        self.lock = threading.Lock()
        self.release = threading.Event()
        self.fault = "healthy"
        self.calls = self.successes = self.leaks = self.inspected = 0
        self.lag = deque(maxlen=16384)
        self.native_worker = self.model = self.universal_app = None

    def before_output(self):
        with self.lock:
            self.calls += 1
        fault = self.fault
        if fault == "slow":
            time.sleep(0.02)
        elif fault == "fail":
            raise RuntimeError("synthetic output failure")
        elif fault == "worker_exit":
            self.arm("healthy")
            raise SystemExit("synthetic logging worker exit")
        elif fault == "blocked" and not self.release.wait(60):
            raise RuntimeError("benchmark block expired")

    def record(self, event):
        with self.lock:
            self.successes += 1
            if self.inspected < 3:
                text = event.data.decode() if hasattr(event, "data") else str(event)
                self.leaks += int(SECRET in text)
                self.inspected += 1

    def emit(self, event):
        self.before_output()
        self.record(event)

    def signal(self, **event):
        self.emit(event)

    def arm(self, fault, release_after=None):
        self.fault = fault
        self.release.clear()
        if fault == "healthy":
            self.release.set()
        if release_after is not None:
            timer = threading.Timer(release_after, self.arm, args=("healthy",))
            timer.daemon = True
            timer.start()

    def health(self):
        import psutil

        with self.lock:
            sink = {
                "calls": self.calls,
                "successes": self.successes,
                "privacy_samples": self.inspected,
                "privacy_leaks": self.leaks,
            }
        if self.universal_app is not None:
            from api_logger import get_status

            logger = get_status(self.universal_app)
        elif self.native_worker is not None:
            logger = self.native_worker.get_status()
        else:
            logger = {}
        process = psutil.Process()
        memory = process.memory_info()
        return {
            "pid": os.getpid(),
            "cpu_seconds": time.process_time(),
            "rss": memory.rss,
            "threads": process.num_threads(),
            "sink": sink,
            "logger": logger,
            "loop_lag_p99_ms": percentile(list(self.lag), 0.99),
        }

    def control(self, path):
        action = path.rsplit("/", 1)[-1]
        if action == "begin":
            self.lag.clear()
        elif action in ("healthy", "slow", "fail", "blocked", "worker_exit"):
            self.arm(action)
        elif action == "block750ms":
            self.arm("blocked", 0.75)
        elif action == "flush" and self.native_worker is not None:
            self.native_worker._flush_event.set()
        elif action == "close":
            before = time.perf_counter()
            if self.universal_app is not None:
                from api_logger import shutdown

                shutdown(self.universal_app)
            elif self.native_worker is not None:
                self.native_worker.shutdown()
            return {"close_seconds": time.perf_counter() - before, **self.health()}
        return self.health()


def django_app(mode, probe, database, bounded, protocol="wsgi"):
    from django.conf import settings

    store = mode == "database"
    capture = mode in ("capture", "database")
    settings.configure(
        SECRET_KEY="synthetic-benchmark-only",
        DEBUG=False,
        ALLOWED_HOSTS=["*"],
        ROOT_URLCONF=__name__,
        INSTALLED_APPS=[
            "django.contrib.contenttypes",
            "rest_framework",
            "drf_api_logger",
        ],
        MIDDLEWARE=["django.middleware.common.CommonMiddleware"]
        if mode == "baseline"
        else [
            "django.middleware.common.CommonMiddleware",
            "drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware",
        ],
        DATABASES={
            "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": database}
        },
        REST_FRAMEWORK={
            "DEFAULT_AUTHENTICATION_CLASSES": [],
            "UNAUTHENTICATED_USER": None,
        },
        DRF_API_LOGGER_DATABASE=store,
        DRF_API_LOGGER_SIGNAL=mode in ("metadata", "capture"),
        DRF_API_LOGGER_ENABLE_CORRELATION=mode not in ("baseline", "disabled"),
        DRF_API_LOGGER_POLICY={
            "default": {
                "headers": capture,
                "request_body": capture,
                "response_body": capture,
            }
        },
        DRF_LOGGER_INTERVAL=1,
        DRF_LOGGER_QUEUE_MAX_BYTES=262144 if bounded else None,
    )
    import django

    django.setup()
    from django.core.wsgi import get_wsgi_application
    from django.urls import path
    from rest_framework.response import Response
    from rest_framework.views import APIView

    from drf_api_logger import API_LOGGER_SIGNAL

    class Items(APIView):
        def get(self, request, item_id):
            return Response({"ok": True, "item_id": item_id})

        def post(self, request, item_id):
            return Response(request.data)

    class Failure(APIView):
        def get(self, request):
            raise RuntimeError("synthetic application failure")

    globals()["urlpatterns"] = [
        path("items/<int:item_id>", Items.as_view()),
        path("error", Failure.as_view()),
    ]
    if mode in ("metadata", "capture"):
        API_LOGGER_SIGNAL.listen += probe.signal
    if store:
        from django.db import connection
        from django.db.models.query import QuerySet

        from drf_api_logger import apps
        from drf_api_logger.models import APILogsModel

        with connection.schema_editor() as editor:
            editor.create_model(APILogsModel)
        probe.native_worker, probe.model = apps.LOGGER_THREAD, APILogsModel
        original_bulk_create = QuerySet.bulk_create

        def controlled_write(queryset, objects, *args, **kwargs):
            if queryset.model is APILogsModel:
                probe.before_output()
                result = original_bulk_create(queryset, objects, *args, **kwargs)
                probe.record(
                    {
                        "body": objects[0].body,
                        "response": objects[0].response,
                        "headers": objects[0].headers,
                    }
                )
                return result
            return original_bulk_create(queryset, objects, *args, **kwargs)

        QuerySet.bulk_create = controlled_write
    if protocol == "asgi":
        from django.core.asgi import get_asgi_application

        return get_asgi_application()
    return get_wsgi_application()


def universal_config(mode, faults):
    from api_logger import LoggerConfig

    capture = mode == "capture"
    extra = (
        {
            "queue_capacity": 64,
            "queue_max_bytes": 1048576,
            "max_event_bytes": 16384,
            "flush_timeout_seconds": 0.05,
            "recovery_initial_backoff_seconds": 0.05,
            "recovery_max_backoff_seconds": 0.2,
        }
        if faults
        else {}
    )
    return LoggerConfig(
        enabled=mode != "disabled",
        capture_headers=capture,
        capture_request_body=capture,
        capture_response_body=capture,
        **extra,
    )


def make_app(framework, mode, probe, database, bounded, faults, django_protocol="wsgi"):
    if framework == "django":
        return django_app(mode, probe, database, bounded, django_protocol)
    from api_logger import instrument

    if framework == "flask":
        from flask import Flask, request

        app = Flask(__name__)
        app.json.sort_keys = False

        @app.route("/items/<int:item_id>", methods=["GET", "POST"])
        def items(item_id):
            return (
                request.get_json()
                if request.method == "POST"
                else {"ok": True, "item_id": item_id}
            )

        @app.get("/error")
        def failure():
            raise RuntimeError("synthetic application failure")
    else:
        from fastapi import FastAPI, Request

        # Annotation resolution needs this name in the defining module's globals.
        globals()["Request"] = Request

        @asynccontextmanager
        async def lifespan(app):
            async def monitor():
                while True:
                    before = time.perf_counter()
                    await asyncio.sleep(0.005)
                    probe.lag.append(
                        max(0, time.perf_counter() - before - 0.005) * 1000
                    )

            task = asyncio.create_task(monitor())
            try:
                yield
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        app = FastAPI(lifespan=lifespan)

        @app.get("/items/{item_id}")
        async def get_item(item_id: int):
            return {"ok": True, "item_id": item_id}

        @app.post("/items/{item_id}")
        async def post_item(item_id: int, request: Request):
            return await request.json()

        @app.get("/error")
        async def failure():
            raise RuntimeError("synthetic application failure")

    if mode != "baseline":
        app = instrument(app, config=universal_config(mode, faults), sink=probe)
        probe.universal_app = app
    return app


def serve(args):
    import faulthandler

    import psutil

    faulthandler.enable()
    psutil.Process().cpu_affinity(args.server_cpus)
    logging.disable(logging.CRITICAL)
    probe = Probe()
    app = make_app(
        args.framework,
        args.mode,
        probe,
        args.database,
        args.bounded,
        args.faults,
        args.django_protocol,
    )
    if (
        args.framework == "fastapi"
        or args.framework == "django"
        and args.django_protocol == "asgi"
    ):
        import uvicorn

        async def controlled(scope, receive, send):
            if scope["type"] == "http" and scope["path"].startswith("/_bench/"):
                result = await asyncio.to_thread(probe.control, scope["path"])
                body = json.dumps(result).encode()
                await send(
                    {
                        "type": "http.response.start",
                        "status": 200,
                        "headers": [(b"content-type", b"application/json")],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
            await app(scope, receive, send)

        uvicorn.run(
            controlled,
            host="127.0.0.1",
            port=args.port,
            access_log=False,
            log_level="critical",
        )
    else:
        from waitress import serve as waitress_serve

        def controlled(environ, start_response):
            if environ["PATH_INFO"].startswith("/_bench/"):
                body = json.dumps(probe.control(environ["PATH_INFO"])).encode()
                start_response(
                    "200 OK",
                    [
                        ("Content-Type", "application/json"),
                        ("Content-Length", str(len(body))),
                    ],
                )
                return [body]
            return app(environ, start_response)

        waitress_serve(
            controlled, host="127.0.0.1", port=args.port, threads=args.wsgi_threads
        )


def control(port, action="health", timeout=3):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/_bench/" + action)
        response = conn.getresponse()
        assert response.status == 200
        return json.loads(response.read())
    finally:
        conn.close()


@contextmanager
def server(framework, mode, args, *, faults=False, bounded=False):
    import psutil

    with tempfile.TemporaryDirectory(prefix="logger-benchmark-") as directory:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--serve",
            "--framework",
            framework,
            "--mode",
            mode,
            "--django-protocol",
            getattr(args, "django_protocol", "wsgi"),
            "--port",
            str(port),
            "--database",
            str(Path(directory) / "logs.sqlite3"),
            "--wsgi-threads",
            str(args.wsgi_threads),
            "--server-cpus",
            *map(str, args.server_cpus),
        ]
        if faults:
            command.append("--faults")
        if bounded:
            command.append("--bounded")
        with open(Path(directory) / "stderr.txt", "w+b") as stderr:
            process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=stderr,
                env={**os.environ, "PYTHONHASHSEED": "0"},
            )
            try:
                deadline = time.monotonic() + 15
                while True:
                    if process.poll() is not None:
                        raise RuntimeError("benchmark server exited before ready")
                    try:
                        ready = control(port, timeout=0.2)
                        break
                    except (OSError, http.client.HTTPException):
                        if time.monotonic() > deadline:
                            raise
                        time.sleep(0.02)
                parent = psutil.Process(process.pid)
                children = parent.children(recursive=True)
                if ready["pid"] not in [process.pid] + [
                    child.pid for child in children
                ]:
                    raise RuntimeError("unexpected benchmark server PID")
                yield port, psutil.Process(ready["pid"])
            except Exception as exc:
                stderr.flush()
                stderr.seek(0)
                diagnostic = stderr.read().decode("utf-8", "replace")[-8000:]
                failure = {
                    "framework": framework,
                    "mode": mode,
                    "python": platform.python_version(),
                    "configuration": vars(args),
                    "exception": type(exc).__name__,
                    "launcher_exit_code": process.poll(),
                    "stderr": diagnostic,
                }
                log_path = ROOT / "build/framework-server-failures.jsonl"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as failure_log:
                    failure_log.write(json.dumps(failure) + "\n")
                print(json.dumps(failure), file=sys.stderr)
                raise
            finally:
                # Terminate only this benchmark's verified child process tree.
                try:
                    descendants = psutil.Process(process.pid).children(recursive=True)
                except psutil.NoSuchProcess:
                    descendants = []
                for child in reversed(descendants):
                    try:
                        child.terminate()
                    except psutil.NoSuchProcess:
                        pass
                process.terminate()
                try:
                    process.wait(5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                _, alive = psutil.wait_procs(descendants, timeout=5)
                for child in alive:
                    child.kill()


def load(port, workload, count, concurrency, rps=None):
    barrier = threading.Barrier(concurrency + 1)
    start = [0.0]
    cpu = time.process_time()

    def worker(index):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        samples, scheduled_samples, errors = [], [], []
        connections = 0
        close_responses = 0
        barrier.wait()
        try:
            for number in range(index, count, concurrency):
                due = start[0] + number / rps if rps else None
                if due is not None:
                    delay = due - time.perf_counter()
                    if delay > 0:
                        time.sleep(delay)
                before = time.perf_counter()
                try:
                    connections += int(conn.sock is None)
                    conn.request(
                        "POST" if workload == "json1k" else "GET",
                        "/items/42",
                        body=BODY if workload == "json1k" else None,
                        headers={
                            "Content-Type": "application/json",
                            "Authorization": SECRET,
                            "Cookie": "token=" + SECRET,
                            "X-Request-ID": "bench-request",
                        },
                    )
                    response = conn.getresponse()
                    close_responses += int(response.will_close)
                    body = response.read()
                    if response.status != 200 or json.loads(body) != (
                        PAYLOAD if workload == "json1k" else TINY
                    ):
                        errors.append("response_mismatch")
                except (OSError, http.client.HTTPException, ValueError) as exc:
                    errors.append(type(exc).__name__)
                    conn.close()
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                after = time.perf_counter()
                samples.append((after - before) * 1000)
                if due is not None:
                    scheduled_samples.append((after - due) * 1000)
                if len(errors) >= 5:
                    break
        finally:
            conn.close()
        return samples, scheduled_samples, errors, connections, close_responses

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(worker, i) for i in range(concurrency)]
        start[0] = time.perf_counter()
        barrier.wait()
        groups = [future.result() for future in futures]
    elapsed = time.perf_counter() - start[0]
    samples = [x for group in groups for x in group[0]]
    scheduled = [x for group in groups for x in group[1]]
    return {
        "requests": len(samples),
        "seconds": elapsed,
        "rps": len(samples) / elapsed,
        "p50_ms": percentile(samples, 0.5),
        "p95_ms": percentile(samples, 0.95),
        "p99_ms": percentile(samples, 0.99),
        "max_ms": max(samples),
        "scheduled_p95_ms": percentile(scheduled, 0.95),
        "scheduled_p99_ms": percentile(scheduled, 0.99),
        "offered_rps": rps,
        "errors": [error for group in groups for error in group[2]],
        "client_cpu_seconds": time.process_time() - cpu,
        "connections_opened": sum(group[3] for group in groups),
        "connection_close_responses": sum(group[4] for group in groups),
    }


def measure(port, process, workload, count, concurrency, rps=None):
    before = control(port, "begin")
    samples, stop = [], threading.Event()

    def monitor():
        import psutil

        while not stop.wait(0.05):
            try:
                samples.append(
                    {"rss": process.memory_info().rss, "threads": process.num_threads()}
                )
            except psutil.NoSuchProcess:
                return

    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        result = load(port, workload, count, concurrency, rps)
    finally:
        stop.set()
        thread.join(1)
    after = control(port)
    result.update(
        before=before,
        after=after,
        server_cpu_seconds=after["cpu_seconds"] - before["cpu_seconds"],
        rss_peak=max([before["rss"], after["rss"]] + [x["rss"] for x in samples]),
        threads_peak=max(
            [before["threads"], after["threads"]] + [x["threads"] for x in samples]
        ),
    )
    return result


def drain(port, expected, mode, framework):
    deadline = time.monotonic() + 5
    while True:
        health = control(port, "flush")
        if mode == "database":
            complete = health["logger"].get("inserted_count", 0) >= expected
        elif framework == "django":
            complete = health["sink"]["successes"] >= expected
        else:
            complete = health["logger"].get("delivered", 0) >= expected
        if complete or time.monotonic() > deadline:
            return health, complete
        time.sleep(0.01)


def source_hash():
    paths = sorted((ROOT / "drf_api_logger").rglob("*.py")) + sorted(
        (ROOT / "packages/api-logger/src").rglob("*.py")
    )
    return hashlib.sha256(
        b"".join(str(p.relative_to(ROOT)).encode() + p.read_bytes() for p in paths)
    ).hexdigest()


def database_failure(args, record):
    with server("django", "database", args, faults=True) as (port, process):
        control(port, "fail")
        failed = measure(port, process, "json1k", args.requests, args.concurrency)
        deadline = time.monotonic() + 5
        while True:
            health = control(port, "flush")
            if health["logger"]["failed_insert_count"] >= args.requests:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("database failure accounting did not settle")
            time.sleep(0.02)
        failed.update(
            framework="django",
            mode="database_exception",
            phase="database_exception",
            drained=health,
        )
        record(failed)
        control(port, "healthy")
        recovered = measure(port, process, "json1k", args.requests, args.concurrency)
        recovered["drained"], recovered["delivery_complete"] = drain(
            port, args.requests, "database", "django"
        )
        recovered.update(
            framework="django", mode="future_delivery", phase="future_delivery"
        )
        record(recovered)
        if (
            failed["errors"]
            or recovered["errors"]
            or not recovered["delivery_complete"]
        ):
            raise RuntimeError("database failure isolation or recovery failed")


def long_stall(framework, args, record):
    with server(framework, "metadata", args, faults=True) as (port, _process):
        control(port, "blocked")
        first = load(port, "tiny", args.requests, args.concurrency)
        time.sleep(5.5)
        stalled = control(port)
        later = load(port, "tiny", args.requests, args.concurrency)
        still_stalled = control(port)
        control(port, "healthy")
        time.sleep(0.3)
        recovery = load(port, "tiny", 100, args.concurrency)
        time.sleep(0.1)
        recovered = control(port)
        record(
            {
                "framework": framework,
                "mode": "long_stall",
                "first": first,
                "stalled": stalled,
                "later": later,
                "still_stalled": still_stalled,
                "recovery": recovery,
                "recovered": recovered,
            }
        )
        if (
            not stalled["logger"]["sink_stalled"]
            or still_stalled["logger"]["pending_count"] > 64
            or any(row["errors"] for row in (first, later, recovery))
            or recovered["logger"]["delivered"] <= stalled["logger"]["delivered"]
            or recovered["logger"]["sink_stalled"]
        ):
            raise RuntimeError("stall detection, isolation or recovery failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--framework", choices=("django", "flask", "fastapi"))
    parser.add_argument("--mode", default="metadata")
    parser.add_argument("--django-protocol", choices=("wsgi", "asgi"), default="wsgi")
    parser.add_argument("--port", type=int)
    parser.add_argument("--database")
    parser.add_argument("--faults", action="store_true")
    parser.add_argument("--bounded", action="store_true")
    parser.add_argument(
        "--suite",
        choices=(
            "steady",
            "faults",
            "database",
            "moderate",
            "database-failure",
            "stall",
        ),
        default="steady",
    )
    parser.add_argument(
        "--frameworks",
        nargs="+",
        choices=("django", "flask", "fastapi"),
        default=["django", "flask", "fastapi"],
    )
    parser.add_argument("--requests", type=int, default=10000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--server-cpus", type=int, nargs="+", default=[4, 8, 10, 12])
    parser.add_argument("--client-cpu", type=int, default=6)
    parser.add_argument("--wsgi-threads", type=int, default=1)
    parser.add_argument("--rps", type=float, default=500)
    parser.add_argument(
        "--output", required=False, default="build/framework-benchmark.json"
    )
    args = parser.parse_args()
    if min(args.requests, args.runs, args.concurrency, args.wsgi_threads) < 1:
        parser.error("requests, runs, concurrency and wsgi-threads must be positive")
    if args.rps <= 0:
        parser.error("rps must be positive")
    if args.resume and args.suite not in ("steady", "database", "moderate"):
        parser.error(
            "resume supports measured steady, database and moderate suites only"
        )
    if args.serve:
        serve(args)
        return
    import psutil

    psutil.Process().cpu_affinity([args.client_cpu])
    result = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "source_sha256": source_hash(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "versions": {
            p: importlib.metadata.version(p)
            for p in (
                "Django",
                "djangorestframework",
                "flask",
                "fastapi",
                "uvicorn",
                "waitress",
                "psutil",
            )
        },
        "configuration": vars(args),
        "runs": [],
    }
    if args.resume:
        previous = json.loads(Path(args.output).read_text(encoding="utf-8"))
        if previous["source_sha256"] != result["source_sha256"]:
            raise ValueError("cannot resume with changed package source")
        for key in ("python", "platform", "versions"):
            if previous[key] != result[key]:
                raise ValueError("cannot resume with changed " + key)
        for key in (
            "suite",
            "requests",
            "concurrency",
            "server_cpus",
            "client_cpu",
            "wsgi_threads",
            "rps",
        ):
            if previous["configuration"][key] != vars(args)[key]:
                raise ValueError("cannot resume with changed " + key)
        previous.setdefault("resumptions", []).append(
            {"configuration": vars(args), "script_sha256": result["script_sha256"]}
        )
        result = previous
    completed = {
        (x.get("framework"), x.get("workload"), x.get("mode"), x.get("run"))
        for x in result["runs"]
        if "run" in x
    }

    def record(entry):
        result["runs"].append(entry)
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8"
        )
        print(
            entry["framework"],
            entry.get("workload"),
            entry.get("mode"),
            entry.get("phase", entry.get("run")),
            round(entry.get("rps", 0)),
            round(entry.get("p95_ms", 0), 2),
            flush=True,
        )

    for framework in args.frameworks:
        if args.suite == "database-failure":
            if framework == "django":
                database_failure(args, record)
        elif args.suite == "stall":
            if framework != "django":
                long_stall(framework, args, record)
        elif args.suite in ("steady", "moderate", "database"):
            scenarios = [
                ("tiny", "baseline"),
                ("tiny", "disabled"),
                ("tiny", "metadata"),
                ("json1k", "baseline"),
                ("json1k", "metadata"),
                ("json1k", "capture"),
            ]
            if args.suite == "database":
                if framework != "django":
                    continue
                scenarios = [("json1k", "baseline"), ("json1k", "database")]
            if args.suite == "moderate":
                scenarios = [("json1k", m) for m in ("baseline", "metadata", "capture")]
            for run in range(args.runs):
                for workload, mode in (
                    scenarios if run % 2 == 0 else reversed(scenarios)
                ):
                    if (framework, workload, mode, run) in completed:
                        continue
                    with server(framework, mode, args) as (port, process):
                        warmup = load(port, workload, 500, args.concurrency)
                        if warmup["errors"]:
                            raise RuntimeError(
                                "warmup response mismatch: " + str(warmup["errors"][:3])
                            )
                        if warmup["connection_close_responses"]:
                            raise RuntimeError(
                                "benchmark requires persistent HTTP connections"
                            )
                        entry = measure(
                            port,
                            process,
                            workload,
                            args.requests,
                            args.concurrency,
                            args.rps if args.suite == "moderate" else None,
                        )
                        if mode not in ("baseline", "disabled"):
                            entry["drained"], entry["delivery_complete"] = drain(
                                port, 500 + args.requests, mode, framework
                            )
                        entry.update(
                            framework=framework, mode=mode, workload=workload, run=run
                        )
                        record(entry)
        else:
            with server(framework, "metadata", args, faults=True) as (port, process):
                load(port, "tiny", 100, args.concurrency)
                phases = (
                    "healthy",
                    "slow",
                    "healthy",
                    "fail",
                    "healthy",
                    "block750ms",
                    "healthy",
                )
                if framework != "django":
                    phases += ("worker_exit", "healthy")
                for phase in phases:
                    control(port, phase)
                    if phase == "healthy":
                        time.sleep(0.3)
                    entry = measure(
                        port, process, "tiny", min(args.requests, 500), args.concurrency
                    )
                    entry.update(
                        framework=framework,
                        mode="metadata",
                        workload="tiny",
                        phase=phase,
                    )
                    record(entry)
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                connection.request("GET", "/error")
                response = connection.getresponse()
                status = response.status
                response.read()
                connection.close()
                record(
                    {
                        "framework": framework,
                        "mode": "application_error",
                        "error_status": status,
                        "healthy_after_error": not load(port, "tiny", 8, 1)["errors"],
                        "close": control(port, "close"),
                    }
                )
            if framework != "django":
                with server(framework, "metadata", args, faults=True) as (
                    port,
                    process,
                ):
                    load(port, "tiny", 100, args.concurrency)
                    control(port, "blocked")
                    for phase in range(4):
                        entry = measure(
                            port,
                            process,
                            "tiny",
                            min(args.requests, 1000),
                            args.concurrency,
                        )
                        entry.update(
                            framework=framework,
                            mode="blocked_output",
                            workload="tiny",
                            phase=phase,
                        )
                        record(entry)
                    closed = control(port, "close")
                    control(port, "healthy")
                    time.sleep(0.1)
                    record(
                        {
                            "framework": framework,
                            "mode": "blocked_shutdown",
                            "close": closed,
                            "after_release": control(port),
                            "healthy_after_close": not load(port, "tiny", 8, 1)[
                                "errors"
                            ],
                        }
                    )
            if framework == "django":
                for bounded in (False, True):
                    with server(
                        framework, "database", args, faults=True, bounded=bounded
                    ) as (port, process):
                        control(port, "blocked")
                        for phase in range(4):
                            entry = measure(
                                port,
                                process,
                                "json1k",
                                min(args.requests, 1000),
                                args.concurrency,
                            )
                            entry.update(
                                framework=framework,
                                mode="database_bounded"
                                if bounded
                                else "database_unbounded",
                                workload="json1k",
                                phase=phase,
                            )
                            record(entry)
                        control(port, "healthy")
                        queued = control(port)
                        expected = (
                            4 * min(args.requests, 1000)
                            - queued["logger"]["dropped_count"]
                        )
                        health, recovered = drain(port, expected, "database", framework)
                        record(
                            {
                                "framework": framework,
                                "mode": "database_recovered",
                                "bounded": bounded,
                                "health": health,
                                "delivery_complete": recovered,
                            }
                        )
    if source_hash() != result["source_sha256"]:
        raise RuntimeError("package source changed during benchmark")


if __name__ == "__main__":
    main()
