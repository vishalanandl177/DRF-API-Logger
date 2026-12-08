"""Preserve individual unittest outcomes and subtests without inferring coverage."""

import time
import unittest

LAST_RESULT = None


class ContractResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []
        self.current = None

    def record_outcome(self, test, outcome, **extra):
        if self.current is None:
            # setUpClass/setUpModule can fail before startTest is called.
            self.records.append(
                {
                    "test_id": test.id(),
                    "outcome": outcome,
                    "subtests": [],
                    "contract": None,
                    "seconds": 0,
                    **extra,
                }
            )
        else:
            if self.current["outcome"] == "passed" or outcome in ("failed", "error"):
                self.current["outcome"] = outcome
            self.current.update(extra)

    def startTest(self, test):
        super().startTest(test)
        method = getattr(test, getattr(test, "_testMethodName", ""), None)
        self.current = {
            "test_id": test.id(),
            "outcome": "passed",
            "subtests": [],
            "contract": getattr(method, "contract", None),
        }
        self.started = time.perf_counter()

    def stopTest(self, test):
        self.current["seconds"] = time.perf_counter() - self.started
        self.records.append(self.current)
        self.current = None
        super().stopTest(test)

    def addFailure(self, test, err):
        self.record_outcome(test, "failed")
        super().addFailure(test, err)

    def addError(self, test, err):
        self.record_outcome(test, "error")
        super().addError(test, err)

    def addSkip(self, test, reason):
        if isinstance(test, unittest.case._SubTest):
            self.current["subtests"].append(
                {"id": test.id(), "outcome": "skipped", "reason": reason}
            )
        self.record_outcome(test, "skipped", reason=reason)
        super().addSkip(test, reason)

    def addExpectedFailure(self, test, err):
        self.record_outcome(test, "expected_failure")
        super().addExpectedFailure(test, err)

    def addUnexpectedSuccess(self, test):
        self.record_outcome(test, "unexpected_success")
        super().addUnexpectedSuccess(test)

    def addSubTest(self, test, subtest, err):
        outcome = "passed" if err is None else "failed"
        self.current["subtests"].append({"id": subtest.id(), "outcome": outcome})
        if err is not None:
            self.current["outcome"] = "failed"
        super().addSubTest(test, subtest, err)


class ContractRunner(unittest.TextTestRunner):
    resultclass = ContractResult

    def run(self, test):
        global LAST_RESULT
        LAST_RESULT = super().run(test)
        return LAST_RESULT
