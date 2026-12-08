"""Prevent new configuration names from escaping the reviewed contract inventory."""

import ast
import json
import re
from pathlib import Path

from django.test import SimpleTestCase

from verification.inventory import discover_settings


class FlagInventory(SimpleTestCase):
    def test_actual_settings_reads_and_reviewed_dynamic_accesses(self):
        root = Path(__file__).resolve().parents[1]
        reads, dynamic = discover_settings(root / "drf_api_logger")
        manifest = json.loads((root / "tests/flag_contracts.json").read_text())
        self.assertEqual(set(reads), set(manifest))
        self.assertEqual(
            dynamic,
            [
                ("configuration.py", "check_configuration"),
                ("correlation.py", "_configured_list"),
                ("metrics/settings.py", "_setting"),
            ],
        )

    def test_all_setting_names_have_contracts_and_test_modules(self):
        root = Path(__file__).resolve().parents[1]
        names = set()
        for path in (root / "drf_api_logger").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and re.fullmatch(r"DRF_(?:API_LOGGER|LOGGER)_[A-Z_]+", node.value)
                ):
                    names.add(node.value)
        manifest = json.loads((root / "tests/flag_contracts.json").read_text())
        self.assertEqual(names, set(manifest))
        for contract in manifest.values():
            self.assertTrue(contract["behavior"])
            for test in contract["tests"]:
                self.assertTrue((root / "tests" / test).exists(), test)
