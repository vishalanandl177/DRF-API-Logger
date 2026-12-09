"""Time-bounded child-process overload probe. Only synthetic values are used."""

import json
import threading
import time

import psutil
from api_logger import LoggerConfig, CallbackSink
from api_logger.delivery import Runtime
from api_logger.pipeline import RequestState


def main():
    entered, release = threading.Event(), threading.Event()

    def blocked(event):
        entered.set()
        release.wait(30)

    config = LoggerConfig(
        queue_capacity=32,
        queue_max_bytes=131072,
        max_event_bytes=4096,
        capture_request_body=True,
        capture_budget_bytes=65536,
        flush_timeout_seconds=0.01,
    )
    runtime = Runtime(config, CallbackSink(blocked))
    runtime.emit({"first": True})
    if not entered.wait(2):
        raise RuntimeError("sink did not start")
    samples = []
    process = psutil.Process()
    try:
        for phase in range(6):
            before = time.perf_counter()
            for _ in range(10000):
                state = RequestState(
                    runtime, "asgi", "POST", "/", [("content-type", "application/json")]
                )
                state.request.observe(b'{"password":"synthetic","value":1}', True)
                state.finish()
            status = runtime.status()
            assert status["pending_count"] <= config.queue_capacity
            assert status["pending_bytes"] <= config.queue_max_bytes
            assert status["capture_bytes"] == 0
            samples.append(
                {
                    "rss": process.memory_info().rss,
                    "threads": process.num_threads(),
                    "seconds": time.perf_counter() - before,
                    "health": status,
                }
            )
        start = time.perf_counter()
        runtime.close()
        close_seconds = time.perf_counter() - start
        assert close_seconds < 0.5
        assert max(s["threads"] for s in samples) == min(s["threads"] for s in samples)
        # A fixed allocator-noise allowance, not a claim of exact RSS accounting.
        assert (
            max(s["rss"] for s in samples[2:]) - min(s["rss"] for s in samples[2:])
            < 4 * 1024 * 1024
        )
        print(json.dumps({"samples": samples, "close_seconds": close_seconds}))
    finally:
        release.set()
        runtime.close()


if __name__ == "__main__":
    main()
