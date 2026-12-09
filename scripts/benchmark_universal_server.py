"""Paired real HTTP benchmark with synthetic data and isolated server processes."""

import argparse
import hashlib
import http.client
import importlib.metadata
import json
import os
import platform
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def serve(mode, port, server_cpu=None):
    import psutil
    import uvicorn
    from api_logger import LoggerConfig, get_status, instrument

    if server_cpu is not None:
        psutil.Process().cpu_affinity([server_cpu])

    class NullSink:
        def emit(self, event):
            pass

    async def endpoint(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                else:
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        health = scope.get("path") == "/health"
        if health:
            status = get_status(app) if mode != "baseline" else {}
            memory = psutil.Process().memory_info()
            status["benchmark_process"] = {
                "pid": os.getpid(),
                "cpu_seconds": time.process_time(),
                "rss": memory.rss,
                "peak_rss": getattr(memory, "peak_wset", None),
            }
            body = json.dumps(status).encode()
        else:
            body = b'{"ok":true}'
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    app = (
        endpoint
        if mode == "baseline"
        else instrument(
            endpoint,
            protocol="asgi",
            sink=NullSink(),
            config=LoggerConfig(
                enabled=mode != "disabled",
                capture_response_body=mode == "capture",
                exclude_paths=("/health",),
            ),
        )
    )
    uvicorn.run(
        app, host="127.0.0.1", port=port, log_level="critical", access_log=False
    )


def requests(port, count):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    samples, errors = [], 0
    try:
        consecutive_errors = 0
        while len(samples) < count:
            started = time.perf_counter_ns()
            try:
                connection.request("GET", "/")
                response = connection.getresponse()
                body = response.read()
            except (OSError, http.client.HTTPException):
                errors += 1
                consecutive_errors += 1
                connection.close()
                if consecutive_errors >= 3:
                    raise
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                continue
            consecutive_errors = 0
            if response.status != 200 or body != b'{"ok":true}':
                errors += 1
            samples.append(time.perf_counter_ns() - started)
    finally:
        connection.close()
    return samples, errors


def measure(mode, count, concurrency, server_cpu=None):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, __file__, "--serve", mode, "--port", str(port)]
        + (["--server-cpu", str(server_cpu)] if server_cpu is not None else []),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONHASHSEED": "0"},
    )
    try:
        deadline = time.monotonic() + 10
        while True:
            if process.poll() is not None:
                raise RuntimeError("benchmark server failed to start")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.02)
        requests(port, 1000)

        def health_snapshot():
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                connection.request("GET", "/health")
                return json.loads(connection.getresponse().read())
            finally:
                connection.close()

        initial = health_snapshot()["benchmark_process"]
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            results = list(
                pool.map(
                    lambda n: requests(port, n),
                    [
                        count // concurrency + (i < count % concurrency)
                        for i in range(concurrency)
                    ],
                )
            )
        elapsed = time.perf_counter() - started
        samples = sorted(value for group, _ in results for value in group)
        health = health_snapshot()
        drain_deadline = time.monotonic() + 2
        while health.get("pending_count", 0) and time.monotonic() < drain_deadline:
            time.sleep(0.005)
            health = health_snapshot()
        final = health["benchmark_process"]
        return {
            "mode": mode,
            "requests": len(samples),
            "concurrency": concurrency,
            "p50_us": samples[len(samples) // 2] / 1000,
            "p95_us": samples[int(len(samples) * 0.95)] / 1000,
            "p99_us": samples[int(len(samples) * 0.99)] / 1000,
            "requests_per_second": len(samples) / elapsed,
            "errors": sum(e for _, e in results),
            "delivery_valid": mode in ("baseline", "disabled")
            or (
                health["accepted"] == count + 1000
                and health["delivered"] == count + 1000
                and not any(
                    health[k]
                    for k in ("failed", "dropped", "unflushed", "pending_count")
                )
            ),
            "server_cpu_seconds": final["cpu_seconds"] - initial["cpu_seconds"],
            "rss_start": initial["rss"],
            "rss_end": final["rss"],
            "peak_rss": final["peak_rss"],
            "health": health,
        }
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        stderr = process.stderr.read().decode("utf-8", "replace")
        if stderr:
            print("Server diagnostics: " + stderr, file=sys.stderr, flush=True)
        process.stderr.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--serve", choices=("baseline", "disabled", "metadata", "capture")
    )
    parser.add_argument("--port", type=int)
    parser.add_argument("--requests", type=int, default=100000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--server-cpu", type=int)
    parser.add_argument("--client-cpu", type=int)
    parser.add_argument("--output", default="universal-server-benchmark.json")
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=("baseline", "disabled", "metadata", "capture"),
        default=("baseline", "disabled", "metadata", "capture"),
    )
    args = parser.parse_args()
    if args.serve:
        serve(args.serve, args.port, args.server_cpu)
        return
    if args.client_cpu is not None:
        import psutil

        psutil.Process().cpu_affinity([args.client_cpu])
    result = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "processor": platform.processor(),
        "server_cpu": args.server_cpu,
        "client_cpu": args.client_cpu,
        "server_hash_seed": 0,
        "order": "alternating forward/reverse",
        "source_sha256": hashlib.sha256(
            b"".join(
                str(path.relative_to(Path(__file__).resolve().parents[1])).encode()
                + path.read_bytes()
                for path in sorted(
                    (
                        Path(__file__).resolve().parents[1] / "packages/api-logger/src"
                    ).rglob("*.py")
                )
            )
        ).hexdigest(),
        "versions": {
            name: importlib.metadata.version(name) for name in ("uvicorn", "psutil")
        },
        "runs": [],
    }
    for index in range(args.runs):
        for mode in args.modes if index % 2 == 0 else reversed(args.modes):
            entry = measure(mode, args.requests, args.concurrency, args.server_cpu)
            entry["run"] = index
            result["runs"].append(entry)
            with open(args.output, "w", encoding="utf-8") as output:
                json.dump(result, output, indent=2)
            print(mode, index, round(entry["p95_us"], 1), flush=True)


if __name__ == "__main__":
    main()
