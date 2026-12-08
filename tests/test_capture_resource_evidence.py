"""Resource ceilings cannot silently drift independently of their calibration."""

import copy
import unittest

from scripts.profile_capture_resources import RULES, fixtures, validate_limits


class CaptureResourceEvidence(unittest.TestCase):
    def fixture(self):
        return {
            "rules": dict(RULES),
            "fixtures": {
                "one": {
                    "reference": {
                        "cpu_us_per_event": [1] * 5,
                        "peak_traced_bytes": [10] * 5,
                    },
                    "cpu_limit_us_per_event": 532,
                    "allocation_limit_bytes": 262304,
                }
            },
        }

    def test_fixed_calibration_is_valid(self):
        validate_limits(self.fixture())

    def test_looser_cpu_memory_or_multiplier_is_rejected(self):
        for kind in ("cpu_limit_us_per_event", "allocation_limit_bytes", "rules"):
            values = self.fixture()
            if kind == "rules":
                values["rules"]["cpu_multiplier"] = 100
            else:
                values["fixtures"]["one"][kind] += 1
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                validate_limits(values)

    def test_short_nonfinite_negative_or_nonnumeric_calibration_is_rejected(self):
        for field in ("cpu_us_per_event", "peak_traced_bytes"):
            for samples in (
                [1] * 4,
                [float("inf")] * 5,
                [-1] * 5,
                [True] * 5,
                ["1"] * 5,
            ):
                values = copy.deepcopy(self.fixture())
                values["fixtures"]["one"]["reference"][field] = samples
                with (
                    self.subTest(field=field, samples=samples),
                    self.assertRaises(ValueError),
                ):
                    validate_limits(values)

    def test_raw_boundary_fixtures_and_chunked_bytes_are_fixed(self):
        cases = fixtures()
        for name, expected in (
            ("json1k", 1024),
            ("request_boundary", 32768),
            ("request_over", 32769),
            ("response_boundary", 65536),
            ("response_over", 65537),
        ):
            self.assertEqual(len(cases[name]["body"]), expected)
        self.assertGreater(len(cases["chunked"]["chunks"]), 1)
        for case in cases.values():
            self.assertEqual(b"".join(case["chunks"]), case["body"])
