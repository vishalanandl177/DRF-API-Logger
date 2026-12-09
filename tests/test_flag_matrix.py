import unittest
from copy import deepcopy

from verification.matrix import REQUIRED_ASPECTS, evaluate


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.hashes = {
            "source_sha256": "source",
            "contracts_sha256": "contracts",
            "tests_sha256": "tests",
        }
        self.manifest = {
            "universal": {
                "enabled": {
                    "cases": {
                        "django": [
                            {"test_id": "reject", "aspect": "unsupported_rejection"}
                        ],
                        "flask": [
                            {"test_id": "flask", "aspect": aspect}
                            for aspect in REQUIRED_ASPECTS
                        ],
                        "fastapi": [
                            {"test_id": "fastapi", "aspect": aspect}
                            for aspect in REQUIRED_ASPECTS
                        ],
                    }
                }
            }
        }
        self.report = {
            **self.hashes,
            "source_unchanged": True,
            "artifact": "run.json",
            "execution_passed": True,
            "records": [
                {"test_id": name, "outcome": "passed", "subtests": []}
                for name in ("reject", "flask", "fastapi")
            ],
        }
        self.report["records"][0]["contract"] = {
            "flag": "enabled",
            "framework": "django",
            "aspect": "unsupported_rejection",
        }
        for record in self.report["records"][1:]:
            record["contract"] = {
                "flag": "enabled",
                "framework": record["test_id"],
                "aspect": "behavior",
            }

    def check(self, report=None):
        return evaluate(self.manifest, [report or self.report], **self.hashes)

    def test_complete_local_contracts_are_separate_from_release(self):
        result = self.check()
        self.assertTrue(result["local_contracts_passed"])
        self.assertIsNone(result["release_accepted"])
        self.assertEqual(result["assessment_scope"], "flag_contracts_and_platforms")
        self.assertEqual(result["rows"][0]["status"], "unsupported_verified")

    def test_missing_case_cannot_pass(self):
        self.report["records"].pop()
        result = self.check()
        self.assertFalse(result["local_contracts_passed"])
        self.assertEqual(
            result["rows"][-1]["missing_tests"], ["fastapi"] * len(REQUIRED_ASPECTS)
        )

    def test_parent_rejection_cannot_certify_an_unexercised_nested_setting(self):
        parent = self.manifest["universal"]["enabled"]
        parent["nested_contracts"] = {
            "enabled.member": {"cases": deepcopy(parent["cases"])}
        }
        row = next(
            r
            for r in self.check()["rows"]
            if r["flag"] == "enabled.member" and r["framework"] == "django"
        )
        self.assertEqual(row["status"], "unverified")
        self.assertEqual(row["missing_tests"], ["reject"])

    def test_named_case_for_another_framework_cannot_certify_a_supported_setting(self):
        self.report["records"][1]["contract"]["framework"] = "fastapi"
        self.assertEqual(self.check()["rows"][1]["status"], "unverified")

    def test_subtest_failures_skips_and_expected_failures_cannot_pass(self):
        for outcome in (
            "failed",
            "error",
            "skipped",
            "expected_failure",
            "unexpected_success",
        ):
            report = deepcopy(self.report)
            report["records"][1]["outcome"] = outcome
            self.assertFalse(self.check(report)["local_contracts_passed"])
        self.report["records"][1]["subtests"] = [{"id": "case", "outcome": "failed"}]
        self.assertFalse(self.check()["local_contracts_passed"])

    def test_source_contract_harness_drift_are_rejected(self):
        for key in (*self.hashes, "source_unchanged"):
            report = {**self.report, key: "changed"}
            self.assertEqual(self.check(report)["rejected_artifacts"], ["run.json"])

    def test_duplicate_ids_and_suite_failure_cannot_pass(self):
        self.report["execution_passed"] = False
        self.assertFalse(self.check()["local_contracts_passed"])
        self.report["execution_passed"] = True
        self.report["records"].append(self.report["records"][0])
        self.assertEqual(self.check()["rejected_artifacts"], ["run.json"])

    def test_single_behavior_case_does_not_certify_flag(self):
        self.manifest["universal"]["enabled"]["cases"]["flask"] = [
            {"test_id": "flask", "aspect": "behavior"}
        ]
        result = self.check()
        self.assertFalse(result["local_contracts_passed"])
        self.assertIn("default", result["rows"][1]["missing_aspects"])

    def test_protocol_evidence_cannot_substitute_for_another_protocol(self):
        refs = self.manifest["universal"]["enabled"]["cases"]["flask"]
        for ref in refs:
            ref["protocol"] = "wsgi"
        refs.append({"test_id": "flask", "aspect": "behavior", "protocol": "asgi"})
        row = self.check()["rows"][1]
        self.assertEqual(row["status"], "unverified")
        self.assertIn("asgi:default", row["missing_protocol_aspects"])

    def test_explicit_service_requirements_do_not_remove_http_requirements(self):
        item = self.manifest["universal"]["enabled"]
        refs = item["cases"]["flask"]
        for ref in refs:
            ref["protocol"] = "wsgi"
        refs.append({"test_id": "flask", "aspect": "behavior", "protocol": "service"})
        item["protocol_requirements"] = {
            "flask": {"wsgi": list(REQUIRED_ASPECTS), "service": ["behavior"]}
        }
        self.assertTrue(self.check()["local_contracts_passed"])
        item["protocol_requirements"]["flask"]["asgi"] = list(REQUIRED_ASPECTS)
        self.assertFalse(self.check()["local_contracts_passed"])
