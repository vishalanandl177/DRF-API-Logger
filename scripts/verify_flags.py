"""Run repository suites and emit source-bound evidence; skips never become passes."""

import argparse
import json
import os
import platform
import sys
import unittest
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite", choices=("native", "universal", "core"), required=True
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--installed-runtime",
        action="store_true",
        help="Import runtime packages from site-packages before exposing checkout tests",
    )
    parser.add_argument(
        "--allow-platform-skips",
        action="store_true",
        help="Development execution only; report still records skipped outcomes",
    )
    parser.add_argument(
        "--allow-windows-fork-skip",
        action="store_true",
        help="Allow the named POSIX fork tests on Windows and retain skipped evidence",
    )
    args = parser.parse_args()
    if args.installed_runtime:
        import importlib

        original_path = sys.path[:]
        sys.path[:] = [
            entry for entry in sys.path if Path(entry or os.getcwd()).resolve() != ROOT
        ]
        try:
            for name in (
                ("drf_api_logger", "api_logger")
                if args.suite == "native"
                else ("api_logger",)
            ):
                module = importlib.import_module(name)
                if (
                    ROOT in Path(module.__file__).resolve().parents
                    and "site-packages" not in Path(module.__file__).parts
                ):
                    raise RuntimeError(
                        "installed runtime resolved to checkout: " + name
                    )
        finally:
            sys.path[:] = original_path
    from verification import results
    from verification.platforms import FORK_TESTS
    from verification.provenance import (
        INTERACTIONS,
        MANIFESTS,
        hashes,
        installed_identity,
    )

    before = hashes()
    if args.suite == "native":
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.test_settings")
        import django

        django.setup()
        from django.test.runner import DiscoverRunner

        class Runner(DiscoverRunner):
            test_runner = results.ContractRunner

        failed = Runner(verbosity=1).run_tests(["tests"])
    else:
        folder = str(ROOT / "packages/api-logger/tests")
        sys.path.insert(0, folder)
        if args.suite == "core":
            suite = unittest.TestSuite()
            for name in (
                "test_core.py",
                "test_flags.py",
                "test_edge_cases.py",
                "test_lifecycle.py",
                "test_worker_fork.py",
                "test_queue_faults.py",
                "test_capture_queue_admission.py",
                "test_resources.py",
                "test_certification_failures.py",
                "test_recovery_boundaries.py",
                "test_metadata_optimization.py",
                "test_deferred_metadata.py",
                "test_metadata_publication.py",
            ):
                suite.addTests(
                    unittest.defaultTestLoader.discover(folder, pattern=name)
                )
        else:
            suite = unittest.defaultTestLoader.discover(folder)
        result = results.ContractRunner(verbosity=1).run(suite)
        failed = not result.wasSuccessful()
    result = results.LAST_RESULT
    origins = {}
    for package, checkout in (
        ("drf_api_logger", ROOT / "drf_api_logger"),
        ("api_logger", ROOT / "packages/api-logger/src/api_logger"),
    ):
        module = sys.modules.get(package)
        if module is None:
            continue
        actual = Path(module.__file__).resolve().parent

        origins[package] = installed_identity(package, actual, checkout, before)
    runtime_matches = all(item["matches_checkout"] for item in origins.values())
    failed = failed or not runtime_matches
    expected = set()
    if args.suite != "core":
        expected.update(
            ref["test_id"]
            for ref in json.loads(INTERACTIONS.read_text())["cases"]
            if ref["test_id"].startswith("tests.") == (args.suite == "native")
        )
        for path in MANIFESTS.values():
            for contract in json.loads(path.read_text(encoding="utf-8")).values():
                for entry in (contract, *contract.get("nested_contracts", {}).values()):
                    for refs in entry.get("cases", {}).values():
                        for ref in refs:
                            if ref["test_id"].startswith("tests.") == (
                                args.suite == "native"
                            ):
                                expected.add(ref["test_id"])
    missing_tests = sorted(expected - {record["test_id"] for record in result.records})
    failed = failed or bool(missing_tests)
    versions = {}
    for name in (
        "drf-api-logger",
        "drf-api-logger-core",
        "Django",
        "djangorestframework",
        "flask",
        "fastapi",
        "starlette",
        "httpx",
        "prometheus-client",
    ):
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    report = {
        "schema_version": 1,
        "suite": args.suite,
        "environment": os.environ.get("TOX_ENV_NAME", args.output.stem),
        "installed_runtime": args.installed_runtime,
        **before,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "versions": versions,
        "tests_run": result.testsRun,
        "records": result.records,
        "package_origins": origins,
        "runtime_matches_checkout": runtime_matches,
        "missing_required_test_ids": missing_tests,
        "execution_passed": not failed,
        "skips": len(result.skipped),
        "suite_acceptance_passed": not failed and not result.skipped,
        "full_contract_acceptance": "not_evaluated",
        "performance_acceptance": "not_evaluated",
        "source_unchanged": before == hashes(),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not report["source_unchanged"]:
        raise RuntimeError("source changed while tests were running")
    skips_block = bool(result.skipped)
    if args.allow_windows_fork_skip and sys.platform == "win32":
        skips_block = any(test.id() not in FORK_TESTS for test, _ in result.skipped)
    return int(bool(failed or skips_block and not args.allow_platform_skips))


if __name__ == "__main__":
    raise SystemExit(main())
