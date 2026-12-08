import copy
import tempfile
import unittest
from pathlib import Path

from verification.native_performance import assess_native


class NativePerformanceEvidence(unittest.TestCase):
    def fixture(self):
        return {
            "reference_revision": "a" * 40,
            "reference_source_sha256": "b" * 64,
            "candidate_source_sha256": "c" * 64,
            "runs": [
                {
                    "protocol": protocol,
                    "workload": workload,
                    "variant": variant,
                    "run": run,
                    "requests": 100000,
                    "errors": [],
                    "connection_close_responses": 0,
                    "delivery_complete": True,
                    "rps": 1000,
                    "p95_ms": 1,
                    "p99_ms": 2,
                }
                for protocol in ("wsgi", "asgi")
                for workload in ("tiny", "json1k")
                for variant in ("reference", "candidate")
                for run in range(5)
            ],
        }

    def test_complete_identical_settings_reference_passes(self):
        self.assertEqual(assess_native(self.fixture())["status"], "passed")

    def test_resume_uses_only_complete_matching_native_pairs(self):
        from scripts.benchmark_native_migration import checkpoint, resume_pairs

        saved = self.fixture()
        saved["configuration"] = {
            "workloads": ["tiny", "json1k"],
            "mode": "metadata",
            "requests": 100000,
            "runs": 5,
        }
        for row in saved["runs"]:
            identity = {
                "native_source_sha256": saved[row["variant"] + "_source_sha256"]
            }
            row.update(mode="metadata", before=identity, drained=identity)
        saved["runs"].pop()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "native.json"
            checkpoint(path, saved)
            current = {**saved, "runs": []}
            self.assertEqual(len(resume_pairs(path, current)), 19)
            self.assertEqual(len(current["runs"]), 38)
            with self.assertRaisesRegex(ValueError, "different source"):
                resume_pairs(path, {**current, "reference_revision": "x" * 40})
            saved["runs"].append(saved["runs"][0])
            checkpoint(path, saved)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                resume_pairs(path, {**current, "runs": []})

    def test_database_reference_can_be_scoped_to_representative_payload(self):
        report = self.fixture()
        report["runs"] = [r for r in report["runs"] if r["workload"] == "json1k"]
        result = assess_native(report, workloads=("json1k",))
        self.assertEqual(result["status"], "passed")
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(assess_native(report)["status"], "unverified")

    def test_slow_candidate_cannot_pass(self):
        report = self.fixture()
        for row in report["runs"]:
            if row["variant"] == "candidate":
                row["rps"] = 900
        self.assertEqual(assess_native(report)["status"], "failed")

    def test_missing_provenance_missing_pairs_and_delivery_failures_block(self):
        baseline = self.fixture()
        for kind in (
            "provenance",
            "pair",
            "duplicate",
            "requests",
            "errors",
            "delivery",
            "connections",
        ):
            report = copy.deepcopy(baseline)
            if kind == "provenance":
                report.pop("reference_source_sha256")
            elif kind == "pair":
                report["runs"].pop()
            elif kind == "duplicate":
                report["runs"].append(report["runs"][0])
            elif kind == "requests":
                report["runs"][0]["requests"] = 99999
            elif kind == "errors":
                report["runs"][0]["errors"] = ["timeout"]
            elif kind == "delivery":
                report["runs"][0]["delivery_complete"] = False
            else:
                report["runs"][0]["connection_close_responses"] = 1
            with self.subTest(kind=kind):
                self.assertEqual(assess_native(report)["status"], "unverified")
