"""Equivalent-mode Django migration gates, separate from enabling logging."""

import math
import re

from .performance import interval


def assess_native(report, *, workloads=("tiny", "json1k")):
    problems = []
    for field, length in (
        ("reference_revision", 40),
        ("reference_source_sha256", 64),
        ("candidate_source_sha256", 64),
    ):
        if not re.fullmatch(
            "[0-9a-f]{" + str(length) + "}", str(report.get(field, ""))
        ):
            problems.append("missing or invalid " + field)
    rows = []
    for protocol in ("wsgi", "asgi"):
        for workload in workloads:
            metrics = {
                "throughput_loss": [],
                "p95_budget_ratio": [],
                "p99_budget_ratio": [],
            }
            errors = []
            for number in range(5):
                pair = {}
                for variant in ("reference", "candidate"):
                    matches = [
                        row
                        for row in report.get("runs", [])
                        if (
                            row.get("protocol"),
                            row.get("workload"),
                            row.get("variant"),
                            row.get("run"),
                        )
                        == (protocol, workload, variant, number)
                    ]
                    if len(matches) != 1:
                        errors.append(f"missing or duplicated {variant} pair {number}")
                        continue
                    row = matches[0]
                    if (
                        row.get("requests", 0) < 100000
                        or row.get("errors")
                        or row.get("connection_close_responses")
                        or not row.get("delivery_complete")
                        or any(
                            type(row.get(key)) not in (int, float)
                            or not math.isfinite(row[key])
                            or row[key] <= 0
                            for key in ("rps", "p95_ms", "p99_ms")
                        )
                    ):
                        errors.append(f"invalid {variant} run {number}")
                        continue
                    pair[variant] = row
                if len(pair) != 2:
                    continue
                baseline, candidate = pair["reference"], pair["candidate"]
                metrics["throughput_loss"].append(
                    1 - candidate["rps"] / baseline["rps"]
                )
                for percentile, floor in (("p95", 0.05), ("p99", 0.1)):
                    key = percentile + "_ms"
                    metrics[percentile + "_budget_ratio"].append(
                        (candidate[key] - baseline[key])
                        / max(floor, 0.03 * baseline[key])
                    )
            evaluated = {
                key: interval(values, 0.03 if key == "throughput_loss" else 1.0)
                for key, values in metrics.items()
            }
            status = (
                "unverified"
                if errors
                else "failed"
                if any(v["status"] == "failed" for v in evaluated.values())
                else "inconclusive"
                if any(v["status"] != "passed" for v in evaluated.values())
                else "passed"
            )
            rows.append(
                {
                    "protocol": protocol,
                    "workload": workload,
                    "status": status,
                    "problems": errors,
                    "metrics": evaluated,
                }
            )
    status = (
        "unverified"
        if problems or any(r["status"] == "unverified" for r in rows)
        else "failed"
        if any(r["status"] == "failed" for r in rows)
        else "inconclusive"
        if any(r["status"] != "passed" for r in rows)
        else "passed"
    )
    return {"status": status, "problems": problems, "rows": rows}
