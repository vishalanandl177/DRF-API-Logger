"""Export a compact source-bound lookup from completed installed flag test runs."""

import argparse
import csv
import hashlib
import json
import shutil
from collections import defaultdict
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def export(functional, coverage, packages, output):
    certificate = read(functional / "certificate.json")
    source = certificate["provenance"]
    matrix = read(functional / "matrix/matrix.json")
    if certificate["unresolved"] or not matrix["local_contracts_passed"]:
        raise ValueError("functional matrix has unresolved cases")
    environments, methods = {}, {}
    for item in certificate["artifacts"]:
        path = functional / item["path"]
        if sha(path) != item["sha256"]:
            raise ValueError("changed functional evidence " + item["path"])
        if path.parent.name != "reports":
            continue
        result = read(path)
        if (
            any(result[k] != v for k, v in source.items())
            or not result["execution_passed"]
            or not result["runtime_matches_checkout"]
        ):
            raise ValueError("source or installed run mismatch " + item["path"])
        records = {r["test_id"]: r for r in result["records"]}
        methods[(path.parent.parent.name, path.name)] = records
        environments[item["path"]] = {
            k: result[k]
            for k in (
                "environment",
                "suite",
                "versions",
                "python",
                "platform",
                "skips",
                "tests_run",
            )
        }
    if len(environments) != 18:
        raise ValueError("expected all installed environments")
    cov, dist = read(coverage / "coverage-receipt.json"), read(packages)
    if (
        cov["provenance"] != source
        or cov["after"] != source
        or dist["provenance"] != source
    ):
        raise ValueError("coverage or distributions measured another snapshot")
    for path, digest in cov["artifacts"].items():
        if sha(coverage / path) != digest:
            raise ValueError("changed coverage evidence " + path)
    for archive in dist["artifacts"]:
        if sha(Path(archive["path"])) != archive["sha256"]:
            raise ValueError("changed distribution")
    output.mkdir(parents=True, exist_ok=True)
    owners = {}
    totals = defaultdict(int)
    with (output / "flag-cases.csv").open("w", newline="", encoding="utf-8") as stream:
        csv_out = csv.writer(stream)
        csv_out.writerow(
            (
                "namespace",
                "flag",
                "framework",
                "outcome",
                "test_scope",
                "wsgi_tests",
                "asgi_tests",
                "service_tests",
            )
        )
        for row in matrix["rows"]:
            ids = defaultdict(set)
            flag, framework = row["flag"], row["framework"]
            aggregate = row["namespace"] == "integration" and flag == "instrument"
            for ref in row["evidence"]:
                if ref["aspect"] not in ("behavior", "unsupported_rejection"):
                    continue
                p = Path(ref["artifact"])
                env = (p.parent.parent.name, p.name)
                record = methods[env][ref["test_id"]]
                meta = record["contract"] or {}
                if record["outcome"] != "passed" or meta.get("framework") != framework:
                    raise ValueError("invalid test evidence for " + flag)
                if aggregate:
                    if meta["flag"] not in (
                        "instrument.framework",
                        "instrument.protocol",
                        "instrument.config",
                        "instrument.sink",
                    ):
                        raise ValueError("unexpected umbrella method")
                elif meta["flag"] != flag:
                    raise ValueError(
                        "indirect flag coverage " + flag + " via " + meta["flag"]
                    )
                ids[ref["protocol"]].add(ref["test_id"])
                if row["status"] == "unsupported_verified" and (
                    meta["aspect"] != "unsupported_rejection" or owners.setdefault(
                        ref["test_id"], (framework, flag)
                    ) != (framework, flag)
                ):
                    raise ValueError("missing direct individual rejection for " + flag)
            if not ids:
                raise ValueError("no observed primary behavior for " + flag)
            scope = "entry-point arguments" if aggregate else "individual"
            totals[scope] += 1
            csv_out.writerow(
                (
                    row["namespace"],
                    flag,
                    framework,
                    row["status"],
                    scope,
                    *(" | ".join(sorted(ids[p])) for p in ("wsgi", "asgi", "service")),
                )
            )
    expected = {
        name
        for ids in certificate["individual_rejection_methods"].values()
        for name in ids
    }
    if set(owners) != expected or len(owners) != 434 or sum(totals.values()) != 666:
        raise ValueError(
            "named rejection or cell inventory differs from the certificate"
        )
    shutil.copyfile(
        functional / "certificate.json", output / "functional-certificate.json"
    )
    checks = {
        "provenance": source,
        "test_lookup_sha256": sha(output / "flag-cases.csv"),
        "lookup_scopes": dict(totals),
        "functional_certificate_sha256": sha(output / "functional-certificate.json"),
        "environments": environments,
        "coverage": {
            "receipt_sha256": sha(coverage / "coverage-receipt.json"),
            "status": cov["status"],
            "modified_native_missing": cov["modified_native_missing"],
            "standalone_trace": read(coverage / "standalone-trace.json")["lines"],
            "native_and_verification": read(coverage / "native-current-coverage.json")[
                "totals"
            ],
            "universal": read(coverage / "universal-current-coverage.json")["totals"],
        },
        "distribution_checks": {
            k: dist[k]
            for k in (
                "twine_check",
                "wheel_and_sdist_builds",
                "sphinx_warnings_as_errors",
                "lint",
                "published",
                "logs_sha256",
            )
        },
        "distribution_sha256": {
            Path(a["path"]).name: a["sha256"] for a in dist["artifacts"]
        },
        "protocols": {
            name: read(functional / name / "protocols.json")["scenarios"]
            for name in ("linux", "windows")
        },
        "assessment_scope": "functional_platform_protocol_coverage_and_packages",
        "release_acceptance": "not_evaluated",
    }
    write_json(output / "checks.json", checks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("functional", "coverage", "packages", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    export(args.functional, args.coverage, args.packages, args.output)
