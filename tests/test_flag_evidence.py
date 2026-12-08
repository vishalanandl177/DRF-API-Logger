import io
import unittest

from verification.results import ContractRunner


class EvidenceTests(unittest.TestCase):
    def test_failure_then_skipped_subtest_and_unexpected_success(self):
        def ordinary_failure(test):
            test.fail("fixture failure")

        self.assertEqual(self.run_case(ordinary_failure)["outcome"], "failed")

        def failure_then_skip(test):
            with test.subTest(case="failed"):
                test.fail("fixture failure")
            with test.subTest(case="skipped"):
                test.skipTest("fixture skip")

        row = self.run_case(failure_then_skip)
        self.assertEqual(row["outcome"], "failed")
        self.assertCountEqual(
            [item["outcome"] for item in row["subtests"]], ["failed", "skipped"]
        )

        @unittest.expectedFailure
        def unexpected_success(test):
            test.assertTrue(True)

        self.assertEqual(
            self.run_case(unexpected_success)["outcome"], "unexpected_success"
        )

    def test_class_setup_error_is_recorded_without_a_started_test(self):
        class Fixture(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                raise RuntimeError("fixture setup")

            def test_case(self):
                pass

        result = ContractRunner(stream=io.StringIO()).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Fixture)
        )
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(result.records[0]["outcome"], "error")
        self.assertIn("setUpClass", result.records[0]["test_id"])

    def run_case(self, method):
        case = type("Fixture", (unittest.TestCase,), {"test_case": method})
        result = ContractRunner(stream=io.StringIO()).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(case)
        )
        self.assertEqual(len(result.records), 1)
        return result.records[0]

    def test_failing_subtest_cannot_be_counted_as_passing_parent(self):
        def method(test):
            with test.subTest(flag="first"):
                test.assertEqual(1, 1)
            with test.subTest(flag="second"):
                test.assertEqual(1, 2)

        row = self.run_case(method)
        self.assertEqual(row["outcome"], "failed")
        self.assertEqual([r["outcome"] for r in row["subtests"]], ["passed", "failed"])

    def test_skip_is_not_evidence_of_success(self):
        def method(test):
            test.skipTest("missing environment")

        self.assertEqual(self.run_case(method)["outcome"], "skipped")

    def test_contract_metadata_and_success_are_preserved(self):
        def method(test):
            test.assertTrue(True)

        method.contract = {"flag": "enabled", "framework": "flask"}
        row = self.run_case(method)
        self.assertEqual(row["contract"], method.contract)
        self.assertEqual(row["outcome"], "passed")

    def test_errors_and_expected_failures_are_not_passes(self):
        def error(test):
            raise RuntimeError("fixture")

        self.assertEqual(self.run_case(error)["outcome"], "error")

        @unittest.expectedFailure
        def expected(test):
            test.fail("fixture")

        self.assertEqual(self.run_case(expected)["outcome"], "expected_failure")
