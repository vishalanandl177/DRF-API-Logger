"""Paired confidence intervals for benchmark measurements and release limits."""

import math
from statistics import mean, stdev


def interval(values, limit):
    """Report a paired interval, applying a release limit only when supplied."""
    if len(values) < 5 or not all(math.isfinite(v) for v in values):
        return {"status": "unverified", "samples": values, "limit": limit}
    # Five paired repetitions: two-sided Student t, four degrees of freedom.
    # Use the same conservative critical value for additional repetitions.
    center = mean(values)
    radius = 2.7764451051977987 * stdev(values) / math.sqrt(len(values))
    lower, upper = center - radius, center + radius
    if limit is None:
        status = "reported"
    elif upper <= limit:
        status = "passed"
    elif lower > limit:
        status = "failed"
    else:
        status = "inconclusive"
    return {
        "status": status,
        "mean": center,
        "lower_95": lower,
        "upper_95": upper,
        "limit": limit,
        "samples": values,
    }


def universal_delivery_complete(row):
    """Check all measured and warmup events against the sink and worker counters."""
    if type(row.get("requests")) is not int:
        return False
    expected = row["requests"] + 500
    drained = row.get("drained") or {}
    sink = drained.get("sink") or {}
    worker = drained.get("logger") or {}
    return (
        row.get("delivery_complete") is True
        and sink.get("privacy_leaks") == 0
        and sink.get("calls") == sink.get("successes") == expected
        and worker.get("accepted") == worker.get("delivered") == expected
        and all(
            worker.get(key) == 0
            for key in (
                "failed",
                "dropped",
                "unflushed",
                "pending_count",
                "pending_bytes",
                "capture_bytes",
                "capture_buffers",
            )
        )
    )


def assess_http(report, *, moderate=False, frameworks=("django", "flask", "fastapi")):
    """Assess saturation or fixed-rate metadata runs without substituting one for the other."""
    rows = []
    failures = []
    runs = report.get("runs", [])
    config = report.get("configuration", {})
    repetitions = config.get("runs", 0)
    if (
        type(config.get("requests")) is not int
        or config["requests"] < 100000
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
        # Keep the native disabled-middleware performance comparison independent.
        limits = (
            {"throughput_loss": 0.02, "p95_budget_ratio": 1.0, "p99_budget_ratio": 1.0}
            if framework == "django"
            else {}
        )
        scenarios = [] if moderate else [("tiny", "disabled", 0.01, 0.02, 0.010, 0.025)]
        if framework != "django":
            scenarios += [
                (workload, "metadata", 0.05, 0.05, 0.100, 0.250)
                for workload in (("json1k",) if moderate else ("tiny", "json1k"))
            ]
        for (
            workload,
            mode,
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
                ):
                    problems.append(f"invalid offered load in pair {number}")
                    continue
                for r in (baseline, candidate):
                    if (
                        r.get("requests") != config.get("requests")
                        or r.get("errors") != []
                        or r.get("connection_close_responses") != 0
                    ):
                        problems.append(f"invalid load run {number}")
                if mode == "metadata" and not universal_delivery_complete(candidate):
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
                key: interval(values, limits.get(key))
                for key, values in metrics.items()
            }
            status = (
                "unverified"
                if problems
                else "failed"
                if any(v["status"] == "failed" for v in evaluated.values())
                else "inconclusive"
                if any(
                    v["status"] not in ("passed", "reported")
                    for v in evaluated.values()
                )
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
