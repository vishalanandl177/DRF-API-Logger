import copy
import tempfile
import unittest
from pathlib import Path

from scripts.assess_reference_performance import assess as assess_reference
from verification.performance import assess_http, interval


class PerformanceEvidence(unittest.TestCase):
    def test_confidence_cannot_hide_noise_or_short_runs(self):
        self.assertEqual(interval([0] * 4, 0.05)["status"], "unverified")
        self.assertEqual(interval([float("nan")] * 5, 0.05)["status"], "unverified")
        self.assertEqual(interval([0.01] * 5, 0.05)["status"], "passed")
        self.assertEqual(interval([0.1] * 5, 0.05)["status"], "failed")
        self.assertEqual(interval([0, 0.1, 0, 0.1, 0], 0.05)["status"], "inconclusive")

    def test_universal_reference_scope_requires_workloads_and_faults(self):
        with tempfile.TemporaryDirectory() as empty:
            groups = assess_reference(Path(empty), universal_only=True)
        self.assertEqual(
            set(groups),
            {"steady", "moderate-flask", "moderate-fastapi", "sink-latency"},
        )
        self.assertTrue(
            all(group["status"] == "unverified" for group in groups.values())
        )

    def fixture(self):
        runs = []
        for framework in ("django", "flask", "fastapi"):
            for workload in ("tiny", "json1k"):
                for mode in ("baseline", "disabled", "metadata"):
                    for run in range(5):
                        runs.append(
                            {
                                "framework": framework,
                                "workload": workload,
                                "mode": mode,
                                "run": run,
                                "requests": 100000,
                                "errors": [],
                                "connection_close_responses": 0,
                                "rps": 1000,
                                "p95_ms": 10,
                                "p99_ms": 20,
                                "after": {"loop_lag_p99_ms": 0.1},
                                "drained": {
                                    "sink": {
                                        "calls": 100500,
                                        "successes": 100500,
                                        "privacy_leaks": 0,
                                    },
                                    "logger": {
                                        "accepted": 100500,
                                        "delivered": 100500,
                                        "dropped": 0,
                                        "failed": 0,
                                        "unflushed": 0,
                                        "pending_count": 0,
                                        "pending_bytes": 0,
                                        "capture_bytes": 0,
                                        "capture_buffers": 0,
                                    },
                                },
                                "delivery_complete": True,
                            }
                        )
        return {"runs": runs, "configuration": {"requests": 100000, "runs": 5}}

    def test_peak_universal_timings_are_descriptive_for_disabled_and_enabled(self):
        report = self.fixture()
        for row in report["runs"]:
            if row["framework"] != "django" and row["mode"] != "baseline":
                row["rps"] = 800
                row.update(p95_ms=100, p99_ms=200, after={"loop_lag_p99_ms": 20})
        result = assess_http(report)
        self.assertEqual(result["status"], "passed")
        for row in result["rows"]:
            metric = row["metrics"]["throughput_loss"]
            if row["framework"] != "django":
                for timing in row["metrics"].values():
                    self.assertEqual(timing["status"], "reported")
                    self.assertIsNone(timing["limit"])
                self.assertAlmostEqual(metric["mean"], 0.20)
                self.assertAlmostEqual(metric["lower_95"], 0.20)
                self.assertAlmostEqual(metric["upper_95"], 0.20)
            else:
                self.assertEqual(metric["limit"], 0.02)

    def test_native_disabled_timing_remains_independent(self):
        for key, value in (("rps", 800), ("p95_ms", 50)):
            with self.subTest(metric=key):
                report = self.fixture()
                for row in report["runs"]:
                    if row["framework"] == "django" and row["mode"] == "disabled":
                        row[key] = value
                self.assertEqual(assess_http(report)["status"], "failed")
                self.assertEqual(
                    assess_http(report, frameworks=("flask", "fastapi"))["status"],
                    "passed",
                )

    def test_additional_declared_pairs_are_not_ignored(self):
        report = self.fixture()
        report["configuration"]["runs"] = 6
        self.assertEqual(assess_http(report)["status"], "unverified")
        extra = [copy.deepcopy(r) for r in report["runs"] if r["run"] == 0]
        for row in extra:
            row["run"] = 5
            if row["mode"] == "metadata":
                row["rps"] = 800
        report["runs"].extend(extra)
        result = assess_http(report)
        self.assertTrue(
            all(
                len(r["metrics"]["throughput_loss"]["samples"]) == 6
                for r in result["rows"]
            )
        )

    def test_missing_duplicate_errors_drops_lag_and_small_samples_block(self):
        for alteration in (
            "missing",
            "duplicate",
            "errors",
            "drops",
            "missing_delivery",
            "privacy_leak",
            "short_sink_count",
            "lag",
            "count",
            "config",
        ):
            report = self.fixture()
            target = next(
                r
                for r in report["runs"]
                if r["framework"] == "fastapi" and r["mode"] == "metadata"
            )
            if alteration == "missing":
                report["runs"].remove(target)
            elif alteration == "duplicate":
                report["runs"].append(target)
            elif alteration == "errors":
                target["errors"] = ["timeout"]
            elif alteration == "drops":
                target["drained"]["logger"]["dropped"] = 1
            elif alteration == "missing_delivery":
                del target["drained"]
            elif alteration == "privacy_leak":
                target["drained"]["sink"]["privacy_leaks"] = 1
            elif alteration == "short_sink_count":
                target["drained"]["sink"]["successes"] -= 1
            elif alteration == "lag":
                target["after"] = {}
            elif alteration == "count":
                target["requests"] = 999
            else:
                report["configuration"]["requests"] = 999
            self.assertEqual(assess_http(report)["status"], "unverified", alteration)

    def test_invalid_timings_are_unverified_without_crashing(self):
        for key in ("rps", "p95_ms", "p99_ms"):
            for invalid in (None, "100", True, 0, -1, float("nan"), float("inf")):
                report = self.fixture()
                report["runs"][0][key] = invalid
                with self.subTest(key=key, invalid=invalid):
                    self.assertEqual(assess_http(report)["status"], "unverified")
        for invalid in (None, "1", True, -1, float("nan"), float("inf")):
            report = self.fixture()
            target = next(r for r in report["runs"] if r["framework"] == "fastapi")
            target["after"]["loop_lag_p99_ms"] = invalid
            with self.subTest(lag=invalid):
                self.assertEqual(assess_http(report)["status"], "unverified")

    def test_moderate_load_requires_offered_rate_and_checks_metadata_latency(self):
        report = self.fixture()
        report["configuration"].update(suite="moderate", rps=500)
        for row in report["runs"]:
            row.update(
                scheduled_p95_ms=10, scheduled_p99_ms=20, offered_rps=500, rps=500
            )
        result = assess_http(report, moderate=True)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(len(result["rows"]), 2)
        self.assertTrue(all(r["workload"] == "json1k" for r in result["rows"]))
        for row in result["rows"]:
            self.assertIsNone(row["metrics"]["throughput_loss"]["limit"])
        self.assertEqual(
            assess_http(report, moderate=True, frameworks=("django",))["status"],
            "unverified",
        )
        for row in report["runs"]:
            if row["mode"] == "metadata":
                row["rps"] = 400
        self.assertEqual(assess_http(report, moderate=True)["status"], "passed")
        for row in report["runs"]:
            if row["mode"] == "metadata":
                row["rps"] = 500
                row["p95_ms"] = 50
                row["scheduled_p95_ms"] = 50
        self.assertEqual(assess_http(report, moderate=True)["status"], "passed")
        for bad in (None, 0, -1, True, "500", float("nan")):
            report["configuration"]["rps"] = bad
            self.assertEqual(assess_http(report, moderate=True)["status"], "unverified")
        report["configuration"].update(suite="steady", rps=500)
        self.assertEqual(assess_http(report, moderate=True)["status"], "unverified")

    def test_moderate_load_rejects_missing_scheduled_latency_or_wrong_rate(self):
        for bad in ("scheduled_p95_ms", "scheduled_p99_ms", "offered_rps", "rps"):
            report = self.fixture()
            report["configuration"].update(suite="moderate", rps=500)
            for row in report["runs"]:
                row.update(scheduled_p95_ms=10, scheduled_p99_ms=20, offered_rps=500)
                if row["framework"] == "flask" and row["mode"] == "baseline":
                    row[bad] = 10 if bad == "offered_rps" else None
            self.assertEqual(assess_http(report, moderate=True)["status"], "unverified")
