"""Join exact manifest cases to local runs; incomplete contracts exit nonzero."""

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from verification.matrix import evaluate
from verification.performance import assess_http
from verification.provenance import MANIFESTS, benchmark_digest, hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--require-platforms", action="store_true")
    parser.add_argument(
        "--performance",
        type=Path,
        help="Attach source-checked real HTTP performance evidence; this does not waive other release gates",
    )
    args = parser.parse_args()
    reports = []
    for path in args.reports:
        report = json.loads(path.read_text(encoding="utf-8"))
        report["artifact"] = path.as_posix()
        reports.append(report)
    result = evaluate(
        {
            key: json.loads(path.read_text(encoding="utf-8"))
            for key, path in MANIFESTS.items()
        },
        reports,
        **hashes(),
    )
    result["environments"] = [
        {
            key: report.get(key)
            for key in (
                "artifact",
                "suite",
                "environment",
                "python",
                "platform",
                "versions",
                "tests_run",
                "execution_passed",
                "skips",
                "installed_runtime",
                "runtime_matches_checkout",
            )
        }
        for report in reports
    ]
    result["summary"] = dict(Counter(row["status"] for row in result["rows"]))
    if args.performance:
        result["assessment_scope"] = "flag_contracts_platforms_and_sampled_http"
        performance = json.loads(args.performance.read_text(encoding="utf-8"))
        current_script = hashlib.sha256(
            (ROOT / "scripts/benchmark_frameworks.py").read_bytes()
        ).hexdigest()
        if (
            performance.get("source_sha256")
            != benchmark_digest(performance.get("platform", ""))
            or performance.get("script_sha256") != current_script
        ):
            result["performance_acceptance"] = {
                "status": "unverified",
                "problems": ["benchmark source or harness hash mismatch"],
            }
        else:
            result["performance_acceptance"] = {
                "artifact": args.performance.as_posix(),
                **assess_http(performance),
            }
    result["open_gates"] = []
    if not result["local_contracts_passed"]:
        result["open_gates"].append(
            "Required behavior/default/boundary/lifetime/protocol cases"
        )
    if result["platform_acceptance"]["status"] != "passed":
        result["open_gates"].append(
            "Required Linux/Windows installed-package environment matrix"
        )
    if args.performance and result["performance_acceptance"]["status"] != "passed":
        result["open_gates"].append(
            "HTTP performance acceptance: " + result["performance_acceptance"]["status"]
        )
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "matrix.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    with (args.output / "matrix.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=(
                "namespace",
                "flag",
                "framework",
                "expected_support",
                "status",
                "missing_tests",
                "missing_aspects",
            ),
        )
        writer.writeheader()
        for row in result["rows"]:
            writer.writerow(
                {
                    key: json.dumps(row[key])
                    if isinstance(row[key], list)
                    else row[key]
                    for key in writer.fieldnames
                }
            )
    print(json.dumps(result["summary"], sort_keys=True))
    return int(
        not result["local_contracts_passed"]
        or args.require_platforms
        and result["platform_acceptance"]["status"] != "passed"
    )


if __name__ == "__main__":
    raise SystemExit(main())
