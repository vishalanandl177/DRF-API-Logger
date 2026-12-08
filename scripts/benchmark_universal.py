"""Reproducible local diagnostic benchmark, not a substitute for server load tests.

Run with --requests 100000 --runs 5 and retain the JSON output. Fixed payloads
are synthetic. No request data, environment secrets or host names are recorded.
"""

import argparse
import asyncio
import hashlib
import json
import os
import platform
import time


async def application(scope, receive, send):
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": b'{"ok":true}'})


async def run(app, requests):
    scope = {"type": "http", "method": "GET", "path": "/", "headers": []}

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        pass

    for _ in range(1000):
        await app(scope, receive, send)
    samples = []
    cpu = time.process_time()
    started = time.perf_counter()
    for _ in range(requests):
        before = time.perf_counter_ns()
        await app(scope, receive, send)
        samples.append(time.perf_counter_ns() - before)
    elapsed = time.perf_counter() - started
    cpu = time.process_time() - cpu
    samples.sort()
    return {
        "p50_us": samples[len(samples) // 2] / 1000,
        "p95_us": samples[int(len(samples) * 0.95)] / 1000,
        "p99_us": samples[int(len(samples) * 0.99)] / 1000,
        "requests_per_second": requests / elapsed,
        "cpu_seconds": cpu,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=100000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--output", required=True)
    parser.add_argument("--legacy", action="store_true")
    args = parser.parse_args()
    result = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "requests": args.requests,
        "runs": args.runs,
        "worker_count": 1,
        "concurrency": 1,
    }
    if args.legacy:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.test_settings")
        from drf_api_logger.utils import mask_sensitive_data

        payload = {f"field_{i}": {"token": "synthetic", "value": i} for i in range(100)}
        result["fixture_sha256"] = hashlib.sha256(
            json.dumps(payload).encode()
        ).hexdigest()
        samples = []
        for _ in range(args.runs):
            start = time.perf_counter()
            for _ in range(args.requests):
                mask_sensitive_data(payload)
            samples.append((time.perf_counter() - start) / args.requests * 1e6)
        result["mask_us_per_event"] = samples
    else:
        from api_logger import (
            instrument,
            LoggerConfig,
            CallbackSink,
            shutdown,
            get_status,
        )

        result["measurements"] = {}
        for mode in ("baseline", "disabled", "metadata", "capture"):
            runs = []
            for _ in range(args.runs):
                config = LoggerConfig(
                    enabled=mode != "disabled", capture_response_body=mode == "capture"
                )

                async def fresh(scope, receive, send):
                    return await application(scope, receive, send)

                app = (
                    fresh
                    if mode == "baseline"
                    else instrument(
                        fresh,
                        protocol="asgi",
                        config=config,
                        sink=CallbackSink(lambda event: None),
                    )
                )
                runs.append(asyncio.run(run(app, args.requests)))
                if mode != "baseline":
                    shutdown(app)
                    runs[-1]["health"] = get_status(app)
            result["measurements"][mode] = runs
    with open(args.output, "w", encoding="utf-8") as output:
        json.dump(result, output, indent=2)
    print(args.output)


if __name__ == "__main__":
    main()
