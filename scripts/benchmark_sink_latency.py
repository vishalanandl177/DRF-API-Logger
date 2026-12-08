"""Collect paired slow/failed output latency against the same uninstrumented app."""

import argparse
import hashlib
import importlib
import importlib.metadata
import json
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import benchmark_frameworks as http
from verification.provenance import hashes

FRAMEWORKS = ("flask", "fastapi")
SCENARIOS = (("saturation", "tiny"), ("saturation", "json1k"), ("moderate", "json1k"))
MODES = ("baseline", "slow", "fail")
RATES = {"flask": 1800, "fastapi": 2500}
WARMUP = 500


def harness_digest():
    return hashlib.sha256(
        Path(__file__).read_bytes() + Path(http.__file__).read_bytes()
    ).hexdigest()


def environment(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    versions = {p: importlib.metadata.version(p) for p in data["versions"]}
    if (
        data["provenance"] != hashes()
        or data["versions"] != versions
        or data["python"] != platform.python_version()
        or data["platform"] != platform.platform()
        or data["scripts"]["benchmark_frameworks"]
        != hashlib.sha256(Path(http.__file__).read_bytes()).hexdigest()
    ):
        raise ValueError("reference environment differs from frozen context")
    for name, recorded in data["roots"].items():
        root = Path(importlib.import_module(name).__file__).resolve().parent
        tree = {
            p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*.py")
        }
        if (
            tree != recorded["files_sha256"]
            or str(root) != recorded["path"]
            or any(root.rglob("*.so"))
        ):
            raise ValueError(f"installed {name} differs from frozen reference")
    return {
        "provenance": data["provenance"],
        "context_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "harness_sha256": harness_digest(),
        "python": data["python"],
        "platform": data["platform"],
        "versions": versions,
    }


def collect(args, framework, load, workload, mode, repetition):
    with http.server(
        framework, "baseline" if mode == "baseline" else "metadata", args
    ) as (port, process):
        warm = http.load(port, workload, WARMUP, args.concurrency)
        if (
            warm["errors"]
            or warm["requests"] != WARMUP
            or warm["connection_close_responses"]
        ):
            raise RuntimeError("HTTP warmup failed")
        if mode != "baseline":
            health, complete = http.drain(port, WARMUP, "metadata", framework)
            if not complete or health["logger"]["delivered"] != WARMUP:
                raise RuntimeError("healthy warmup delivery failed")
            http.control(port, mode)
        row = http.measure(
            port,
            process,
            workload,
            args.requests,
            args.concurrency,
            RATES[framework] if load == "moderate" else None,
        )
        row.update(
            framework=framework, load=load, workload=workload, mode=mode, run=repetition
        )
        if mode != "baseline":
            # Releasing the fault happens after all timing samples have been collected.
            health = http.control(port, "healthy")
            deadline = time.monotonic() + 5
            while health["logger"]["pending_count"] and time.monotonic() < deadline:
                time.sleep(0.01)
                health = http.control(port)
            row["drained"] = health
        return row


def write(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def plan(repetitions):
    return [
        (f, load, work, i)
        for i in range(repetitions)
        for f in FRAMEWORKS
        for load, work in SCENARIOS
    ]


def order(index):
    return MODES[index % len(MODES) :] + MODES[: index % len(MODES)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=100000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if min(args.requests, args.runs) < 1:
        parser.error("positive --requests and --runs required")
    import psutil

    args.concurrency, args.server_cpus, args.client_cpu, args.wsgi_threads = (
        8,
        [4],
        6,
        1,
    )
    args.django_protocol = "wsgi"
    # http.server captures its arguments as JSON if a server fails.
    path, context_path = args.output, args.context
    args.output, args.context = str(path), str(context_path)
    psutil.Process().cpu_affinity([args.client_cpu])
    stamp = environment(context_path)
    config = {
        "suite": "sink-latency",
        "requests": args.requests,
        "runs": args.runs,
        "warmup": WARMUP,
        "concurrency": 8,
        "server_cpus": [4],
        "client_cpu": 6,
        "wsgi_threads": 1,
        "moderate_rps": RATES,
        "baseline": "no instrumentation",
        "slow_sink_seconds": 0.02,
    }
    report = {**stamp, "configuration": config, "runs": []}
    if args.resume and path.exists():
        previous = json.loads(path.read_text(encoding="utf-8"))
        if any(previous[k] != v for k, v in report.items() if k != "runs"):
            raise ValueError(
                "checkpoint environment, source, harness or configuration changed"
            )
        report = previous
    elif path.exists():
        raise ValueError("output already exists; use --resume or a fresh path")
    tasks = plan(args.runs)
    keys = [(f, load, work, m, i) for f, load, work, i in tasks for m in order(i)]
    seen = [
        (r["framework"], r["load"], r["workload"], r["mode"], r["run"])
        for r in report["runs"]
    ]
    if len(seen) % len(MODES) or seen != keys[: len(seen)]:
        raise ValueError("checkpoint must contain complete ordered triplets")
    for f, load, work, i in tasks[len(seen) // len(MODES) :]:
        rows = [collect(args, f, load, work, m, i) for m in order(i)]
        if stamp != environment(context_path):
            raise ValueError("environment changed during triplet")
        for row in rows:
            row["triplet_finished_utc"] = datetime.now(timezone.utc).isoformat()
        report["runs"].extend(rows)
        write(path, report)
        print(
            f"{len(report['runs'])}/{len(keys)} {f} {load} {work} repetition {i + 1}",
            flush=True,
        )


if __name__ == "__main__":
    main()
