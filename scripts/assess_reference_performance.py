"""Assess local reference measurements. Exit nonzero for a missing or unmet gate."""

import argparse
import hashlib
import io
import json
import math
import re
import runpy
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import benchmark_sink_latency as sink_timing
from scripts.benchmark_native_migration import native_hash
from scripts.reference_component_scope import compare as compare_components
from verification.native_performance import assess_native
from verification.performance import assess_http, interval, universal_delivery_complete
from verification.provenance import hashes


def released_native_hash(revision):
    """Match the Linux server fingerprint against the Git release's actual bytes."""
    if re.fullmatch("[0-9a-f]{40}", revision) is None:
        raise ValueError("supply a full recorded Git commit")
    archive = subprocess.check_output(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "archive",
            "--format=tar",
            revision,
            "drf_api_logger",
        ],
        cwd=ROOT,
    )
    result = hashlib.sha256()
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        members = (m for m in tree if m.isfile() and m.name.endswith(".py"))
        for member in sorted(members, key=lambda m: PurePosixPath(m.name).parts):
            result.update(member.name.encode() + b"\0")
            result.update(tree.extractfile(member).read() + b"\0")
    return result.hexdigest()


def check_environment(report, reference):
    for key in ("python", "platform"):
        if report[key] != reference[key]:
            raise ValueError(f"{key} differs from saturation reference")
    versions = {k.lower(): v for k, v in reference["versions"].items()}
    required = {"django", "djangorestframework", "uvicorn", "waitress", "psutil"}
    if "reference_revision" not in report:
        required |= {"flask", "fastapi"}
    if {k.lower() for k in report["versions"]} != required or any(
        versions.get(k.lower()) != v for k, v in report["versions"].items()
    ):
        raise ValueError("dependency versions differ from saturation reference")
    for key, value in {
        "concurrency": 8,
        "server_cpus": [4],
        "client_cpu": 6,
        "wsgi_threads": 1,
    }.items():
        if report["configuration"][key] != value:
            raise ValueError(f"reference configuration mismatch: {key}")


def check_healthy_rows(report, native=False):
    for row in report["runs"]:
        if (
            row["requests"] != report["configuration"]["requests"]
            or row["errors"]
            or row["connection_close_responses"]
        ):
            raise ValueError("incomplete or failed HTTP run")
        if row["mode"] in ("baseline", "disabled"):
            continue
        status = row["drained"]
        expected = 500 + row["requests"]
        if row["delivery_complete"] is not True or status["sink"]["privacy_leaks"]:
            raise ValueError("output did not satisfy delivery or privacy checks")
        logger = status["logger"]
        if row["mode"] == "database":
            if (
                logger["inserted_count"] != expected
                or logger["dropped_count"]
                or logger["failed_insert_count"]
            ):
                raise ValueError("native database write accounting mismatch")
        elif status["sink"]["successes"] != expected:
            raise ValueError("sink delivery count mismatch")
        if (
            not native
            and row["framework"] != "django"
            and not universal_delivery_complete(row)
        ):
            raise ValueError("universal delivery accounting mismatch")


def check_http_inventory(report, name, *, universal_only=False):
    config = report["configuration"]
    compared = (
        ["django", "flask", "fastapi"] if name == "steady" else [name.split("-")[1]]
    )
    configured = set(config["frameworks"])
    if universal_only and name == "steady":
        compared = ["flask", "fastapi"]
        configured.discard("django")
    if configured != set(compared) or config["django_protocol"] != "wsgi":
        raise ValueError("wrong reference frameworks or protocol")
    cases = [("json1k", mode) for mode in ("baseline", "metadata", "capture")]
    if name == "steady":
        cases += [("tiny", mode) for mode in ("baseline", "disabled", "metadata")]
    expected = {
        (f, w, m, n) for f in compared for w, m in cases for n in range(config["runs"])
    }
    actual = [
        (r["framework"], r["workload"], r["mode"], r["run"])
        for r in report["runs"]
        if not (universal_only and name == "steady" and r["framework"] == "django")
    ]
    if len(actual) != len(expected) or set(actual) != expected:
        raise ValueError("missing, duplicated or unexpected HTTP run")
    for resume in report.get("resumptions", ()):
        resumed = resume["configuration"]
        if any(
            resumed[key] != config[key]
            for key in config
            if key not in ("output", "resume")
        ):
            raise ValueError("configuration changed on resumption")


def assess_sink_latency(report, context_path, expected_provenance=None):
    config = report["configuration"]
    if (
        report["context_sha256"]
        != hashlib.sha256(context_path.read_bytes()).hexdigest()
    ):
        raise ValueError("incorrect reference context")
    context = json.loads(context_path.read_text(encoding="utf-8"))
    if (
        report["provenance"] != context["provenance"]
        or report["provenance"] != (expected_provenance or hashes())
        or any(report[k] != context[k] for k in ("platform", "python", "versions"))
        or report["harness_sha256"] != sink_timing.harness_digest()
    ):
        raise ValueError("sink comparison source or environment mismatch")
    if config != {
        "suite": "sink-latency",
        "baseline": "no instrumentation",
        "requests": 100000,
        "runs": 5,
        "warmup": 500,
        "concurrency": 8,
        "moderate_rps": sink_timing.RATES,
        "slow_sink_seconds": 0.02,
        "server_cpus": [4],
        "client_cpu": 6,
        "wsgi_threads": 1,
    }:
        raise ValueError("sink comparison protocol differs from the predeclared plan")
    expected = [
        (f, load, w, m, i)
        for f, load, w, i in sink_timing.plan(config["runs"])
        for m in sink_timing.order(i)
    ]
    runs = report["runs"]
    actual = [
        (r["framework"], r["load"], r["workload"], r["mode"], r["run"]) for r in runs
    ]
    if actual != expected:
        raise ValueError("missing, duplicated or misordered sink comparison triplets")
    lookup = dict(zip(actual, runs))
    result = []
    for framework in sink_timing.FRAMEWORKS:
        for load, workload in sink_timing.SCENARIOS:
            for mode in ("slow", "fail"):
                metrics = {"p95_budget_ratio": [], "p99_budget_ratio": []}
                if framework == "fastapi":
                    metrics["loop_lag_delta_ms"] = []
                faults, delivered, dropped, errors = 0, 0, 0, []
                for number in range(config["runs"]):
                    base = lookup[(framework, load, workload, "baseline", number)]
                    candidate = lookup[(framework, load, workload, mode, number)]
                    moderate = load == "moderate"
                    rate = sink_timing.RATES[framework] if moderate else None
                    for row in (base, candidate):
                        if (
                            row["errors"]
                            or row["connection_close_responses"]
                            or row["requests"] != config["requests"]
                        ):
                            errors.append(
                                f"HTTP response or completion error in repetition {number}"
                            )
                        if row["offered_rps"] != rate:
                            raise ValueError("incorrect offered rate")
                        if not math.isfinite(row["rps"]) or row["rps"] <= 0:
                            raise ValueError("invalid throughput")
                    if base["before"]["logger"] or base["after"]["sink"]["calls"]:
                        raise ValueError("instrumentation found in baseline")
                    before = candidate["before"]["logger"]
                    health = candidate["drained"]
                    logger = health["logger"]
                    if before["delivered"] != config["warmup"] or any(
                        before[k] for k in ("dropped", "failed", "pending_count")
                    ):
                        raise ValueError("unhealthy warmup")
                    if (
                        logger["delivered"] + logger["dropped"] + logger["failed"]
                        != config["warmup"] + candidate["requests"]
                        or logger["delivered"] != health["sink"]["successes"]
                        or health["sink"]["calls"]
                        != logger["failed"] + logger["delivered"]
                        or any(
                            logger[k]
                            for k in (
                                "pending_count",
                                "pending_bytes",
                                "unflushed",
                                "capture_bytes",
                                "capture_buffers",
                            )
                        )
                        or health["sink"]["privacy_leaks"]
                    ):
                        errors.append(
                            f"loss, privacy or reservation accounting error in repetition {number}"
                        )
                    after = candidate["after"]["logger"]
                    if (
                        not after["dropped"]
                        or (mode == "fail" and not after["failed"])
                        or (
                            mode == "slow"
                            and (
                                after["failed"]
                                or after["delivered"] <= before["delivered"]
                            )
                        )
                    ):
                        errors.append(
                            f"expected {mode} overload unobserved in repetition {number}"
                        )
                    dropped += logger["dropped"]
                    delivered += logger["delivered"] - before["delivered"]
                    faults += logger["failed"]
                    prefix = "scheduled_" if moderate else ""
                    for key, floor in (("p95", 0.100), ("p99", 0.250)):
                        a, b = (r[prefix + key + "_ms"] for r in (base, candidate))
                        if not all(
                            type(v) in (int, float) and math.isfinite(v) and v > 0
                            for v in (a, b)
                        ):
                            raise ValueError("invalid latency")
                        metrics[key + "_budget_ratio"].append(
                            (b - a) / max(floor, 0.05 * a)
                        )
                    if framework == "fastapi":
                        a, b = (
                            r["after"]["loop_lag_p99_ms"] for r in (base, candidate)
                        )
                        if not all(
                            type(v) in (int, float) and math.isfinite(v) and v >= 0
                            for v in (a, b)
                        ):
                            raise ValueError("invalid loop lag")
                        metrics["loop_lag_delta_ms"].append(b - a)
                measured = {k: interval(v, None) for k, v in metrics.items()}
                result.append(
                    {
                        "framework": framework,
                        "load": load,
                        "workload": workload,
                        "mode": mode,
                        "status": "failed" if errors else "passed",
                        "problems": errors,
                        "metrics": measured,
                        "delivered": delivered,
                        "failed": faults,
                        "dropped": dropped,
                    }
                )
    return {
        "status": "passed"
        if all(r["status"] == "passed" for r in result)
        else "failed",
        "rows": result,
    }


def assess(
    directory,
    revision=None,
    measured_root=ROOT,
    native_scopes=None,
    context_path=None,
    *,
    universal_only=False,
):
    provenance = runpy.run_path(str(measured_root / "verification/provenance.py"))
    current = provenance["hashes"]()
    http_script = (measured_root / "scripts/benchmark_frameworks.py").read_bytes()
    http_digest = hashlib.sha256(http_script).hexdigest()
    groups = {}
    names = ["steady", "moderate-flask", "moderate-fastapi", "sink-latency"]
    if not universal_only:
        native_digest = hashlib.sha256(
            (measured_root / "scripts/benchmark_native_migration.py").read_bytes()
            + http_script
        ).hexdigest()
        candidate = native_hash(measured_root)
        released = None
        names.extend(("native-database", "native-migration"))
    for name in names:
        path = directory / f"{name}-current.json"
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            config = report["configuration"]
            steady = json.loads(
                (directory / "steady-current.json").read_text(encoding="utf-8")
            )
            check_environment(report, steady)
            if name == "sink-latency":
                groups[name] = assess_sink_latency(
                    report,
                    context_path or directory / "dec8-reference-context.json",
                    current,
                )
            elif name.startswith("native-"):
                if released is None:
                    released = released_native_hash(revision)
                applicability = None
                if report["provenance"] != current:
                    if not native_scopes:
                        raise ValueError(
                            "native comparison used a different whole-source candidate"
                        )
                    old, new = native_scopes
                    applicability = compare_components(old, new)
                    if (
                        json.loads(old.read_text(encoding="utf-8"))["provenance"]
                        != report["provenance"]
                        or json.loads(new.read_text(encoding="utf-8"))["provenance"]
                        != current
                        or not applicability["native_measurements_applicable"]
                    ):
                        raise ValueError(
                            "native dependency equivalence was not established"
                        )
                workloads = (
                    ("json1k",) if name == "native-database" else ("tiny", "json1k")
                )
                mode = "database" if name == "native-database" else "metadata"
                if (
                    report["reference_revision"] != revision
                    or report["reference_source_sha256"] != released
                    or report["candidate_source_sha256"] != candidate
                    or report["harness_sha256"] != native_digest
                    or config["mode"] != mode
                    or config["runs"] != 5
                    or len(report["runs"]) != 20 * len(workloads)
                    or any(row["mode"] != mode for row in report["runs"])
                ):
                    raise ValueError(
                        "native reference, candidate, harness or scenario mismatch"
                    )
                for row in report["runs"]:
                    source = report[row["variant"] + "_source_sha256"]
                    if any(
                        row[stage]["native_source_sha256"] != source
                        for stage in ("before", "drained")
                    ):
                        raise ValueError(
                            "native import origin differs from measured source"
                        )
                check_healthy_rows(report, native=True)
                groups[name] = assess_native(report, workloads=workloads)
                if applicability:
                    groups[name]["component_equivalence"] = applicability
            else:
                if (
                    report["script_sha256"] != http_digest
                    or report["source_sha256"]
                    != provenance["benchmark_digest"](report["platform"])
                    or any(
                        r["script_sha256"] != http_digest
                        for r in report.get("resumptions", [])
                    )
                ):
                    raise ValueError("HTTP source or harness mismatch")
                check_http_inventory(report, name, universal_only=universal_only)
                if universal_only and name == "steady":
                    report = {
                        **report,
                        "runs": [
                            r for r in report["runs"] if r["framework"] != "django"
                        ],
                    }
                check_healthy_rows(report)
                if name == "steady":
                    if config["suite"] != "steady":
                        raise ValueError("expected saturation workload")
                    groups[name] = assess_http(
                        report,
                        frameworks=sink_timing.FRAMEWORKS
                        if universal_only
                        else config["frameworks"],
                    )
                else:
                    framework = name.split("-")[1]
                    if config["rps"] != {"flask": 1800, "fastapi": 2500}[framework]:
                        raise ValueError(
                            "offered rate differs from the reference workload"
                        )
                    groups[name] = assess_http(
                        report, moderate=True, frameworks=(framework,)
                    )
        except (
            OSError,
            KeyError,
            TypeError,
            ValueError,
            subprocess.CalledProcessError,
        ) as error:
            groups[name] = {"status": "unverified", "problems": [str(error)]}
    return groups


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "build")
    parser.add_argument(
        "--reference-revision",
        help="Git revision for native Django migration comparisons",
    )
    parser.add_argument(
        "--universal-only",
        action="store_true",
        help="Assess only Flask/FastAPI HTTP correctness and sink accounting, reporting timings as measurements",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--measured-checkout",
        type=Path,
        default=ROOT,
        help="Checkout or verified source snapshot used by the evidence",
    )
    parser.add_argument(
        "--native-scopes",
        nargs=2,
        type=Path,
        metavar=("MEASURED", "CANDIDATE"),
        help="Verify unchanged native components across two whole-source snapshots",
    )
    parser.add_argument(
        "--context",
        type=Path,
        help="Installed candidate context recorded before sink timing",
    )
    args = parser.parse_args()
    if not args.universal_only and not args.reference_revision:
        parser.error("--reference-revision is required for native Django comparisons")
    groups = assess(
        args.directory,
        args.reference_revision,
        args.measured_checkout.resolve(),
        args.native_scopes,
        args.context,
        universal_only=args.universal_only,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(groups, indent=2) + "\n", encoding="utf-8")
    for name, group in groups.items():
        print(f"{name}: {group['status']}")
    sys.exit(any(group["status"] != "passed" for group in groups.values()))
