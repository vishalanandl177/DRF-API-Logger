"""Paired confidence intervals for the agreed, unrelaxed performance limits."""

import math
from statistics import mean, stdev


def interval(values, limit):
    if len(values) < 5 or not all(math.isfinite(v) for v in values):
        return {"status": "unverified", "samples": values, "limit": limit}
    # Five paired repetitions: two-sided Student t, four degrees of freedom.
    # Use the same conservative critical value for additional repetitions.
    center = mean(values)
    radius = 2.7764451051977987 * stdev(values) / math.sqrt(len(values))
    lower, upper = center - radius, center + radius
    return {
        "status": "passed"
        if upper <= limit
        else "failed"
        if lower > limit
        else "inconclusive",
        "mean": center,
        "lower_95": lower,
        "upper_95": upper,
        "limit": limit,
        "samples": values,
    }


def assess_http(report, *, moderate=False, frameworks=("django", "flask", "fastapi")):
    """Assess saturation or fixed-rate metadata runs without substituting one for the other."""
    rows = []
    failures = []
    runs = report.get("runs", [])
    config = report.get("configuration", {})
    repetitions = config.get("runs", 0)
    if (
        config.get("requests", 0) < 100000
        or type(repetitions) is not int
        or repetitions < 5
    ):
        failures.append("at least five paired runs of 100000 requests are required")
        repetitions = 5
    valid_rate = (
        type(config.get("rps")) in (int, float)
        and math.isfinite(config["rps"])
        and config["rps"] > 0
    )
    if moderate and (config.get("suite") != "moderate" or not valid_rate):
        failures.append("moderate runs require a fixed positive offered rate")
    for framework in frameworks:
        scenarios = (
            [] if moderate else [("tiny", "disabled", 0.02, 0.01, 0.02, 0.010, 0.025)]
        )
        if framework != "django":
            scenarios += [
                (workload, "metadata", 0.05, 0.05, 0.05, 0.100, 0.250)
                for workload in (("json1k",) if moderate else ("tiny", "json1k"))
            ]
        for (
            workload,
            mode,
            throughput,
            p95ratio,
            p99ratio,
            p95floor,
            p99floor,
        ) in scenarios:
            metrics = {
                "throughput_loss": [],
                "p95_budget_ratio": [],
                "p99_budget_ratio": [],
            }
            if framework == "fastapi" and mode == "metadata":
                metrics["loop_lag_delta_ms"] = []
            problems = []
            for number in range(repetitions):

                def pick(
                    selected, framework=framework, workload=workload, number=number
                ):
                    found = [
                        r
                        for r in runs
                        if (
                            r.get("framework"),
                            r.get("workload"),
                            r.get("mode"),
                            r.get("run"),
                        )
                        == (framework, workload, selected, number)
                    ]
                    return found[0] if len(found) == 1 else None

                baseline, candidate = pick("baseline"), pick(mode)
                if baseline is None or candidate is None:
                    problems.append(f"missing or duplicated pair {number}")
                    continue
                prefix = "scheduled_" if moderate else ""
                if any(
                    type(r.get(key)) not in (int, float)
                    or not math.isfinite(r[key])
                    or r[key] <= 0
                    for r in (baseline, candidate)
                    for key in ("rps", prefix + "p95_ms", prefix + "p99_ms")
                ):
                    problems.append(f"invalid timing in pair {number}")
                    continue
                if moderate and (
                    not valid_rate
                    or any(
                        r.get("offered_rps") != config["rps"]
                        for r in (baseline, candidate)
                    )
                    or baseline["rps"] < 0.95 * config["rps"]
                ):
                    problems.append(f"invalid offered load in pair {number}")
                    continue
                for r in (baseline, candidate):
                    if (
                        r.get("requests", 0) < 100000
                        or r.get("errors")
                        or r.get("connection_close_responses")
                    ):
                        problems.append(f"invalid load run {number}")
                if mode == "metadata":
                    status = candidate.get("drained", {}).get("logger", {})
                    if not candidate.get("delivery_complete") or any(
                        status.get(k, 0)
                        for k in (
                            "dropped",
                            "failed",
                            "unflushed",
                            "pending_count",
                            "pending_bytes",
                        )
                    ):
                        problems.append(f"incomplete delivery {number}")
                metrics["throughput_loss"].append(
                    1 - candidate["rps"] / baseline["rps"]
                )
                for percentile, ratio, floor in (
                    ("p95", p95ratio, p95floor),
                    ("p99", p99ratio, p99floor),
                ):
                    key = prefix + percentile + "_ms"
                    metrics[percentile + "_budget_ratio"].append(
                        (candidate[key] - baseline[key])
                        / max(floor, ratio * baseline[key])
                    )
                if "loop_lag_delta_ms" in metrics:
                    old = baseline.get("after", {}).get("loop_lag_p99_ms")
                    new = candidate.get("after", {}).get("loop_lag_p99_ms")
                    if any(
                        type(value) not in (int, float)
                        or not math.isfinite(value)
                        or value < 0
                        for value in (old, new)
                    ):
                        problems.append(f"missing event-loop timing {number}")
                    else:
                        metrics["loop_lag_delta_ms"].append(new - old)
            evaluated = {
                key: interval(
                    values,
                    throughput
                    if key == "throughput_loss"
                    else 0.250
                    if key == "loop_lag_delta_ms"
                    else 1.0,
                )
                for key, values in metrics.items()
            }
            status = (
                "unverified"
                if problems
                else "failed"
                if any(v["status"] == "failed" for v in evaluated.values())
                else "inconclusive"
                if any(v["status"] != "passed" for v in evaluated.values())
                else "passed"
            )
            rows.append(
                {
                    "framework": framework,
                    "workload": workload,
                    "mode": mode,
                    "status": status,
                    "problems": problems,
                    "metrics": evaluated,
                }
            )
    if not rows:
        failures.append("no applicable performance scenarios")
    return {
        "status": "unverified"
        if failures or any(r["status"] == "unverified" for r in rows)
        else "failed"
        if any(r["status"] == "failed" for r in rows)
        else "inconclusive"
        if any(r["status"] == "inconclusive" for r in rows)
        else "passed",
        "problems": failures,
        "rows": rows,
    }
