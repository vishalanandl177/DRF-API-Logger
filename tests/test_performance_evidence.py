import copy
import unittest

from verification.performance import assess_http, interval


class PerformanceEvidence(unittest.TestCase):
    def test_confidence_cannot_hide_noise_or_short_runs(self):
        self.assertEqual(interval([0] * 4, 0.05)["status"], "unverified")
        self.assertEqual(interval([float("nan")] * 5, 0.05)["status"], "unverified")
        self.assertEqual(interval([0.01] * 5, 0.05)["status"], "passed")
        self.assertEqual(interval([0.1] * 5, 0.05)["status"], "failed")
        self.assertEqual(interval([0, 0.1, 0, 0.1, 0], 0.05)["status"], "inconclusive")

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
                                "rps": 1000,
                                "p95_ms": 10,
                                "p99_ms": 20,
                                "after": {"loop_lag_p99_ms": 0.1},
                                "drained": {"logger": {"dropped": 0}},
                                "delivery_complete": True,
                            }
                        )
        return {"runs": runs, "configuration": {"requests": 100000, "runs": 5}}

    def test_complete_evidence_passes_and_real_regression_fails(self):
        report = self.fixture()
        self.assertEqual(assess_http(report)["status"], "passed")
        for row in report["runs"]:
            if row["framework"] == "fastapi" and row["mode"] == "metadata":
                row["rps"] = 800
        self.assertEqual(assess_http(report)["status"], "failed")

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
            row.update(scheduled_p95_ms=10, scheduled_p99_ms=20, offered_rps=500)
        result = assess_http(report, moderate=True)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(len(result["rows"]), 2)
        self.assertTrue(all(r["workload"] == "json1k" for r in result["rows"]))
        self.assertEqual(
            assess_http(report, moderate=True, frameworks=("django",))["status"],
            "unverified",
        )
        for row in report["runs"]:
            if row["mode"] == "metadata":
                row["p95_ms"] = 50
                row["scheduled_p95_ms"] = 50
        self.assertEqual(assess_http(report, moderate=True)["status"], "failed")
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
                    row[bad] = 10 if bad in ("offered_rps", "rps") else None
            self.assertEqual(assess_http(report, moderate=True)["status"], "unverified")
