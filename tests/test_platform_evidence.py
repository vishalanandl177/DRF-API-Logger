import unittest

from verification.platforms import ENVIRONMENTS, FORK_TESTS, assess


class PlatformEvidence(unittest.TestCase):
    def fixture(self):
        return [
            {
                "environment": name,
                "platform": system,
                "python": python + ".99",
                "suite": suite,
                "versions": {
                    "drf-api-logger": "1.5.0",
                    "Django": "5.2.0",
                    "djangorestframework": "3.16.0",
                    **{k: v + ".0" for k, v in deps.items()},
                },
                "execution_passed": True,
                "installed_runtime": True,
                "runtime_matches_checkout": True,
                "records": [
                    {
                        "test_id": test_id,
                        "outcome": "skipped" if system == "Windows" else "passed",
                    }
                    for test_id in sorted(FORK_TESTS)
                ],
            }
            for system in ("Windows", "Linux")
            for name, (python, suite, deps) in ENVIRONMENTS.items()
        ]

    def test_complete_required_matrix_passes(self):
        self.assertEqual(assess(self.fixture())["status"], "passed")

    def test_each_windows_fork_skip_requires_its_own_linux_pass(self):
        reports = self.fixture()
        linux = next(row for row in reports if row["platform"] == "Linux")
        linux["records"].pop()
        self.assertNotEqual(assess(reports)["status"], "passed")

    def test_missing_duplicate_failed_stale_environment_cannot_pass(self):
        reports = self.fixture()
        self.assertNotEqual(assess(reports[:-1])["status"], "passed")
        self.assertNotEqual(assess(reports + [reports[0]])["status"], "passed")
        for key, value in (
            ("python", "3.9.0"),
            ("suite", "wrong"),
            ("versions", {}),
            ("execution_passed", False),
            ("installed_runtime", False),
            ("runtime_matches_checkout", False),
        ):
            reports = self.fixture()
            reports[0][key] = value
            self.assertNotEqual(assess(reports)["status"], "passed")

    def test_clean_install_and_skip_rules(self):
        reports = self.fixture()
        versions = next(r for r in reports if r["suite"] == "core")["versions"]
        for package, value in (
            ("flask", "3.1.0"),
            ("drf-api-logger", None),
            ("Django", None),
            ("djangorestframework", None),
            ("drf-api-logger-core", "1.5.0"),
        ):
            with self.subTest(package=package):
                original = versions.get(package)
                versions[package] = value
                self.assertNotEqual(assess(reports)["status"], "passed")
                versions[package] = original
        reports = self.fixture()
        reports[-1]["records"][0]["outcome"] = "skipped"
        self.assertNotEqual(assess(reports)["status"], "passed")
        reports = self.fixture()
        reports[0]["records"].append({"test_id": "other", "outcome": "skipped"})
        self.assertNotEqual(assess(reports)["status"], "passed")
