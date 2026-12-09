"""Calibrate and then evaluate a fixed shared-core JSON capture envelope.

Calibration uses only standard-library chunk assembly and JSON parsing. Freeze
its output before measuring the logger. The predeclared CPU ceiling is 500us
plus 32 times the worst calibrated mean parsing cost; the transient allocation
ceiling is 256KiB plus 16 times the calibrated peak. These capture-specific
ceilings do not change metadata throughput or HTTP latency gates.
"""

import argparse
import hashlib
import json
import math
import platform
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from verification.provenance import hashes

RULES = {
    "cpu_multiplier": 32,
    "cpu_floor_us": 500,
    "allocation_multiplier": 16,
    "allocation_floor_bytes": 262144,
}


def validate_limits(budgets):
    if budgets.get("rules") != RULES:
        raise ValueError("capture calibration rules changed")
    for fixture in budgets["fixtures"].values():
        reference_values = fixture["reference"]
        cpu = reference_values["cpu_us_per_event"]
        allocations = reference_values["peak_traced_bytes"]
        if (
            len(cpu) < 5
            or len(allocations) < 5
            or any(
                type(value) not in (int, float) or not math.isfinite(value) or value < 0
                for value in cpu + allocations
            )
        ):
            raise ValueError("invalid calibration measurements")
        if fixture["cpu_limit_us_per_event"] != 500 + 32 * max(cpu) or fixture[
            "allocation_limit_bytes"
        ] != 262144 + 16 * max(allocations):
            raise ValueError("capture limits do not match the frozen calibration rule")


def fixtures():
    def padded(size):
        value = {"password": "CAPTURE_FIXTURE_SECRET", "padding": ""}
        value["padding"] = "x" * (
            size - len(json.dumps(value, separators=(",", ":")).encode())
        )
        return json.dumps(value, separators=(",", ":")).encode()

    cases = [
        (name, padded(size), size)
        for name, size in (
            ("json1k", 1024),
            ("request_boundary", 32768),
            ("request_over", 32769),
            ("response_boundary", 65536),
            ("response_over", 65537),
        )
    ]
    cases += [
        (
            "many_keys",
            json.dumps(
                {
                    "password": "CAPTURE_FIXTURE_SECRET",
                    **{f"key{i}": i for i in range(1200)},
                }
            ).encode(),
            65536,
        ),
        ("too_many_nodes", json.dumps(list(range(4097))).encode(), 65536),
        ("too_deep", b"[" * 34 + b"0" + b"]" * 34, 65536),
        (
            "malformed",
            b'{"password":"CAPTURE_FIXTURE_SECRET","broken":' + b" " * 32000,
            65536,
        ),
        ("chunked", padded(8192), 32),
    ]
    return {
        name: {
            "body": body,
            "chunks": tuple(
                body[i : i + chunk_size] for i in range(0, len(body), chunk_size)
            ),
        }
        for name, body, chunk_size in cases
    }


def reference(case):
    decoded = []
    for limit in (32768, 65536):
        # Fixed raw input caps also apply to the calibration reference.
        if len(case["body"]) > limit:
            continue
        raw = b"".join(case["chunks"])
        try:
            decoded.append(json.loads(raw))
        except (ValueError, RecursionError):
            pass
    return decoded


def measurements(operation, settle, batch, repeats):
    for _ in range(20):
        operation()
    settle()
    cpu = []
    for _ in range(repeats):
        start = time.process_time_ns()
        for _ in range(batch):
            operation()
        settle()
        cpu.append((time.process_time_ns() - start) / batch / 1000)
    peaks = []
    for _ in range(repeats):
        tracemalloc.start()
        before = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        operation()
        settle()
        peaks.append(tracemalloc.get_traced_memory()[1] - before)
        tracemalloc.stop()
    return {"cpu_us_per_event": cpu, "peak_traced_bytes": peaks}


def fixture_metadata(case):
    return {
        "body_bytes": len(case["body"]),
        "chunks_per_direction": len(case["chunks"]),
        "body_sha256": hashlib.sha256(case["body"]).hexdigest(),
    }


def calibrate(args):
    result = {
        "kind": "capture_resource_calibration",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cpu": args.cpu,
        "batch": args.batch,
        "repeats": args.repeats,
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "rules": RULES,
        "fixtures": {},
        "scope": "universal shared JSON capture core; application buffers and total RSS are outside this envelope",
    }
    for name, case in fixtures().items():
        observed = measurements(
            lambda case=case: reference(case), lambda: None, args.batch, args.repeats
        )
        result["fixtures"][name] = {
            **fixture_metadata(case),
            "reference": observed,
            "cpu_limit_us_per_event": 500 + 32 * max(observed["cpu_us_per_event"]),
            "allocation_limit_bytes": 262144 + 16 * max(observed["peak_traced_bytes"]),
        }
    return result


def measure(args):
    import api_logger
    from api_logger import LoggerConfig
    from api_logger.delivery import Runtime
    from api_logger.pipeline import RequestState

    actual = Path(api_logger.__file__).resolve().parent
    checkout = ROOT / "packages/api-logger/src/api_logger"

    def fingerprint(folder):
        return {
            path.relative_to(folder).as_posix(): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in folder.rglob("*.py")
        }

    if fingerprint(actual) != fingerprint(checkout) or any(
        path.suffix in (".so", ".pyd") for path in actual.iterdir()
    ):
        raise RuntimeError(
            "resource measurement runtime does not match the Python candidate"
        )

    budget_path = ROOT / args.budgets
    budget_bytes = budget_path.read_bytes()
    budgets = json.loads(budget_bytes)
    validate_limits(budgets)
    if (
        budgets.get("harness_sha256")
        != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        or budgets.get("python") != platform.python_version()
        or budgets.get("platform") != platform.platform()
        or budgets.get("cpu") != args.cpu
        or budgets.get("batch") != args.batch
        or budgets.get("repeats") != args.repeats
    ):
        raise ValueError("calibration provenance does not match this measurement")
    if set(budgets["fixtures"]) != set(fixtures()):
        raise ValueError("calibration fixture inventory mismatch")
    result = {
        "kind": "capture_resource_measurement",
        "provenance": hashes(),
        "calibration_sha256": hashlib.sha256(budget_bytes).hexdigest(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "runtime_origin": str(actual),
        "fixtures": {},
    }
    for name, case in fixtures().items():
        budget = budgets["fixtures"][name]
        if any(budget[key] != value for key, value in fixture_metadata(case).items()):
            raise ValueError("fixture changed after calibration")

        class Sink:
            checked = 0

            def emit(self, event):
                if self.checked < 3:
                    if b"CAPTURE_FIXTURE_SECRET" in event.data:
                        raise AssertionError("fixture credential escaped masking")
                    self.checked += 1

        runtime = Runtime(
            LoggerConfig(capture_request_body=True, capture_response_body=True), Sink()
        )
        runtime.start()

        def settle(runtime=runtime):
            deadline = time.monotonic() + 5
            while runtime.status()["pending_count"]:
                if time.monotonic() >= deadline:
                    raise RuntimeError("delivery did not drain")
                time.sleep(0.0005)
            status = runtime.status()
            if any(
                status[key]
                for key in (
                    "dropped",
                    "failed",
                    "unflushed",
                    "pending_bytes",
                    "capture_bytes",
                    "capture_buffers",
                )
            ):
                raise RuntimeError("capture accounting, privacy or delivery failed")

        def operation(runtime=runtime, case=case):
            state = RequestState(
                runtime,
                "asgi",
                "POST",
                "/fixture",
                [("content-type", "application/json"), ("x-request-id", "fixed-id")],
            )
            state.route, state.status_code = "/fixture", 200
            state.response_headers = [("content-type", "application/json")]
            for chunk in case["chunks"]:
                state.request.observe(chunk)
                state.response.observe(chunk)
            state.request.observe(b"", True)
            state.response.observe(b"", True)
            state.finish()

        try:
            observed = measurements(operation, settle, args.batch, args.repeats)
            cpu_pass = (
                max(observed["cpu_us_per_event"]) <= budget["cpu_limit_us_per_event"]
            )
            allocation_pass = (
                max(observed["peak_traced_bytes"]) <= budget["allocation_limit_bytes"]
            )
            result["fixtures"][name] = {
                **fixture_metadata(case),
                "measurements": observed,
                "cpu_limit_us_per_event": budget["cpu_limit_us_per_event"],
                "allocation_limit_bytes": budget["allocation_limit_bytes"],
                "cpu_passed": cpu_pass,
                "allocation_passed": allocation_pass,
                "status": "passed" if cpu_pass and allocation_pass else "failed",
                "delivery": runtime.status(),
            }
            print(name, result["fixtures"][name]["status"], flush=True)
        finally:
            runtime.close()
    result["status"] = (
        "passed"
        if all(row["status"] == "passed" for row in result["fixtures"].values())
        else "failed"
    )
    if hashes()["source_sha256"] != result["provenance"]["source_sha256"]:
        raise RuntimeError("runtime source changed during capture measurement")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("calibrate", "measure"))
    parser.add_argument("--cpu", type=int, default=4)
    parser.add_argument("--batch", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--budgets", default="build/capture-resource-budgets.json")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.batch < 1 or args.repeats < 5:
        parser.error("positive batch and at least five repetitions are required")
    import psutil

    psutil.Process().cpu_affinity([args.cpu])
    output = ROOT / args.output
    if args.action == "calibrate" and output.exists():
        parser.error("calibration output already exists; use a new explicit path")
    result = calibrate(args) if args.action == "calibrate" else measure(args)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    if result.get("status") == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
