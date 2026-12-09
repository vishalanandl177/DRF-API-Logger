"""Compare native Django revisions with identical HTTP settings and dependencies.

The reference is exported read-only from a recorded Git commit. No checkout,
installed package, user branch, or public service is changed.
"""

import argparse
import hashlib
import importlib.metadata
import io
import json
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import benchmark_frameworks as http
from verification.native_performance import assess_native
from verification.provenance import hashes


def checkpoint(path, result):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(result, indent=2), encoding="utf-8")
    temp.replace(path)


def resume_pairs(path, current):
    """Only reuse complete, successful pairs from this exact reference setup."""
    prior = json.loads(path.read_text(encoding="utf-8"))
    if any(prior.get(key) != value for key, value in current.items() if key != "runs"):
        raise ValueError(
            "native checkpoint belongs to a different source or experiment"
        )
    grouped = {}
    for row in prior["runs"]:
        key = (row["protocol"], row["workload"], row["run"])
        variant = row["variant"]
        if (
            key[0] not in ("asgi", "wsgi")
            or key[1] not in current["configuration"]["workloads"]
            or not 0 <= key[2] < current["configuration"]["runs"]
            or variant not in ("reference", "candidate")
            or row["mode"] != current["configuration"]["mode"]
            or row["requests"] != current["configuration"]["requests"]
            or row["errors"]
            or row["connection_close_responses"]
            or not row["delivery_complete"]
            or any(
                row[s]["native_source_sha256"] != current[variant + "_source_sha256"]
                for s in ("before", "drained")
            )
        ):
            raise ValueError("invalid native checkpoint row")
        pair = grouped.setdefault(key, {})
        if variant in pair:
            raise ValueError("duplicate native checkpoint row")
        pair[variant] = row
    complete = {key for key, pair in grouped.items() if len(pair) == 2}
    current["runs"].extend(
        row
        for row in prior["runs"]
        if (row["protocol"], row["workload"], row["run"]) in complete
    )
    return complete


def native_hash(root):
    return hashlib.sha256(
        b"".join(
            path.relative_to(root).as_posix().encode()
            + b"\0"
            + path.read_bytes()
            + b"\0"
            for path in sorted((root / "drf_api_logger").rglob("*.py"))
        )
    ).hexdigest()


def export_reference(revision, destination, repository=ROOT):
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", revision + "^{commit}"],
        cwd=repository,
        text=True,
    ).strip()
    archive = subprocess.check_output(
        ["git", "archive", "--format=tar", commit, "drf_api_logger"], cwd=repository
    )
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        for member in tree.getmembers():
            if not member.isfile():
                continue
            path = (destination / member.name).resolve()
            if not path.is_relative_to(destination.resolve()):
                raise ValueError("reference archive escapes its temporary directory")
            path.parent.mkdir(parents=True, exist_ok=True)
            with tree.extractfile(member) as stream:
                path.write_bytes(stream.read())
    return commit


def serve():
    source = Path(os.environ["API_LOGGER_BENCH_NATIVE_ROOT"]).resolve()
    sys.path.insert(0, str(source))
    import drf_api_logger

    origin = Path(drf_api_logger.__file__).resolve()
    if not origin.is_relative_to(source / "drf_api_logger"):
        raise RuntimeError("benchmark imported the wrong native package")
    provenance = {
        "native_source_root": str(source),
        "native_source_sha256": native_hash(source),
    }
    original_health = http.Probe.health

    def health(self):
        return {**original_health(self), **provenance}

    http.Probe.health = health
    http.main()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-revision", default="HEAD")
    parser.add_argument("--reference-repository", type=Path, default=ROOT)
    parser.add_argument("--requests", type=int, default=100000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--server-cpus", type=int, nargs="+", default=[4])
    parser.add_argument("--client-cpu", type=int, default=6)
    parser.add_argument("--wsgi-threads", type=int, default=1)
    parser.add_argument("--mode", choices=("metadata", "database"), default="metadata")
    parser.add_argument(
        "--workloads", nargs="+", choices=("tiny", "json1k"), default=["tiny", "json1k"]
    )
    parser.add_argument("--output", default="build/native-migration.json")
    parser.add_argument(
        "--resume", action="store_true", help="Reuse exact-source completed pairs"
    )
    args = parser.parse_args()
    if min(args.requests, args.runs, args.concurrency, args.wsgi_threads) < 1:
        parser.error("counts must be positive")
    import psutil

    psutil.Process().cpu_affinity([args.client_cpu])
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    http.__file__ = __file__
    with tempfile.TemporaryDirectory(prefix="native-logger-reference-") as folder:
        reference = Path(folder)
        commit = export_reference(
            args.reference_revision, reference, args.reference_repository
        )
        result = {
            "reference_revision": commit,
            "reference_source_sha256": native_hash(reference),
            "candidate_source_sha256": native_hash(ROOT),
            "provenance": hashes(),
            "harness_sha256": hashlib.sha256(
                Path(__file__).read_bytes()
                + (ROOT / "scripts/benchmark_frameworks.py").read_bytes()
            ).hexdigest(),
            "configuration": {
                **{k: v for k, v in vars(args).items() if k != "resume"},
                "reference_repository": str(args.reference_repository),
            },
            "python": platform.python_version(),
            "platform": platform.platform(),
            "versions": {
                name: importlib.metadata.version(name)
                for name in (
                    "django",
                    "djangorestframework",
                    "uvicorn",
                    "waitress",
                    "psutil",
                )
            },
            "runs": [],
        }
        completed = (
            resume_pairs(output, result) if args.resume and output.exists() else set()
        )
        for protocol in ("wsgi", "asgi"):
            args.django_protocol = protocol
            for workload in args.workloads:
                for number in range(args.runs):
                    if (protocol, workload, number) in completed:
                        continue
                    variants = (
                        ("reference", "candidate")
                        if number % 2 == 0
                        else ("candidate", "reference")
                    )
                    for variant in variants:
                        source = reference if variant == "reference" else ROOT
                        os.environ["API_LOGGER_BENCH_NATIVE_ROOT"] = str(source)
                        with http.server("django", args.mode, args) as (port, process):
                            warmup = http.load(port, workload, 500, args.concurrency)
                            if warmup["errors"] or warmup["connection_close_responses"]:
                                raise RuntimeError("reference warmup failed")
                            row = http.measure(
                                port, process, workload, args.requests, args.concurrency
                            )
                            row["drained"], row["delivery_complete"] = http.drain(
                                port, 500 + args.requests, args.mode, "django"
                            )
                            if (
                                row["before"]["native_source_sha256"]
                                != result[variant + "_source_sha256"]
                                or row["drained"]["native_source_sha256"]
                                != result[variant + "_source_sha256"]
                            ):
                                raise RuntimeError("native source provenance mismatch")
                            row.update(
                                protocol=protocol,
                                workload=workload,
                                variant=variant,
                                run=number,
                                mode=args.mode,
                            )
                            result["runs"].append(row)
                            result["assessment"] = assess_native(
                                result, workloads=args.workloads
                            )
                            checkpoint(output, result)
                            print(
                                protocol,
                                workload,
                                variant,
                                number,
                                round(row["rps"]),
                                flush=True,
                            )
                            if row["errors"] or not row["delivery_complete"]:
                                raise RuntimeError(
                                    "native response or delivery failure"
                                )
        if native_hash(ROOT) != result["candidate_source_sha256"]:
            raise RuntimeError("candidate changed during measurement")
        result["assessment"] = assess_native(result, workloads=args.workloads)
        checkpoint(output, result)
        print(json.dumps(result["assessment"], indent=2))


if __name__ == "__main__":
    serve() if "--serve" in sys.argv else main()
