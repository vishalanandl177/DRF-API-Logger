"""Collect source-bound native, standalone fallback and universal statement coverage."""

import argparse
import hashlib
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def standalone(output):
    # This subprocess runs under -I and has no optional companion or coverage dependency.
    import importlib.util

    import drf_api_logger

    actual = Path(drf_api_logger.__file__).resolve().parent / "compatibility.py"
    if (
        "site-packages" not in actual.parts
        or importlib.util.find_spec("api_logger") is not None
    ):
        raise ValueError("isolated installed native distribution required")
    expected = ROOT / "drf_api_logger/compatibility.py"
    if sha(actual) != sha(expected):
        raise ValueError("standalone fallback source differs from checkout")
    code_name, seen = os.path.normcase(str(actual)), set()

    def trace_lines(frame, event, arg):
        if event == "line":
            seen.add(frame.f_lineno)
        return trace_lines

    def trace_calls(frame, event, arg):
        if event == "call" and os.path.normcase(frame.f_code.co_filename) == code_name:
            return trace_lines
        return None

    sys.argv = [
        "certify_standalone.py",
        "--output",
        str(output / "standalone-tests.json"),
    ]
    sys.settrace(trace_calls)
    try:
        runpy.run_path(str(ROOT / "scripts/certify_standalone.py"), run_name="__main__")
    finally:
        sys.settrace(None)
    if not seen or sha(actual) != sha(expected):
        raise ValueError("standalone masking fallback trace missing or stale")
    write(
        output / "standalone-trace.json",
        {"installed": str(actual), "source_sha256": sha(actual), "lines": sorted(seen)},
    )


def maintenance_close():
    """Close an initialized runtime while its startup call is awaiting registration."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    from api_logger import CallbackSink, LoggerConfig
    from api_logger.delivery import Runtime, coordinator

    reached, resume = threading.Event(), threading.Event()
    runtime = Runtime(
        LoggerConfig(recovery_enabled=True), CallbackSink(lambda event: None)
    )
    register = runtime._register_maintenance

    def delayed_registration():
        reached.set()
        if not resume.wait(5):
            raise RuntimeError("registration barrier timed out")
        register()

    with (
        patch.object(runtime, "_register_maintenance", delayed_registration),
        patch.object(coordinator, "register", wraps=coordinator.register) as observed,
        ThreadPoolExecutor(max_workers=1) as thread,
    ):
        start = thread.submit(runtime.start)
        try:
            if not reached.wait(5):
                raise RuntimeError("startup registration was never reached")
            runtime.close()
        finally:
            resume.set()
        start.result(timeout=5)
        observed.assert_not_called()
    state = runtime.status()
    if state["state"] != "closed" or state["worker_alive"] or state["pending_count"]:
        raise AssertionError("closed runtime left a worker or pending delivery")
    print("Closed runtime stayed unregistered after suspended startup resumed.")


def collect(output, interpreter, revision):
    from coverage import CoverageData

    sys.path.insert(0, str(ROOT))
    from verification.provenance import hashes

    if output.exists():
        raise ValueError("use a new directory for source-bound coverage")
    output.mkdir(parents=True)
    before = hashes()
    write(output / "before.json", before)
    commands = []

    def run(name, command):
        commands.append(command)
        with (output / (name + ".log")).open("wb") as stream:
            subprocess.run(
                command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT, check=True
            )
        if hashes() != before:
            raise ValueError("source, tests or contracts changed during coverage")

    native_data, universal_data = (
        output / ".coverage-native",
        output / ".coverage-universal",
    )
    cov = [sys.executable, "-m", "coverage"]
    django = ["-m", "django", "test"]
    settings = ["--settings=tests.test_settings", "--noinput"]
    run(
        "native",
        [
            *cov,
            "run",
            f"--data-file={native_data}",
            "--source=drf_api_logger,verification",
            *django,
            "tests",
            *settings,
        ],
    )
    run(
        "standalone",
        [
            str(interpreter),
            "-I",
            str(Path(__file__).resolve()),
            "standalone",
            str(output),
        ],
    )
    standalone_report = json.loads((output / "standalone-tests.json").read_text())
    if (
        any(standalone_report[k] != v for k, v in before.items())
        or not standalone_report["runtime_matches_checkout"]
    ):
        raise ValueError("standalone tests ran against a different snapshot")
    # Merge only the lines observed in the matching installed fallback file.
    fallback = json.loads((output / "standalone-trace.json").read_text())
    path = ROOT / "drf_api_logger/compatibility.py"
    if sha(path) != fallback["source_sha256"]:
        raise ValueError("installed trace cannot be mapped to the checkout")
    data = CoverageData(basename=native_data)
    data.read()
    if str(path) not in data.measured_files():
        raise ValueError("native coverage did not measure the checked-out file")
    data.add_lines({str(path): fallback["lines"]})
    data.write()
    run(
        "native-json",
        [
            *cov,
            "json",
            f"--data-file={native_data}",
            "-o",
            str(output / "native-current-coverage.json"),
        ],
    )
    run(
        "universal",
        [
            *cov,
            "run",
            f"--data-file={universal_data}",
            "--source=api_logger",
            "-m",
            "unittest",
            "discover",
            "-s",
            "packages/api-logger/tests",
        ],
    )
    run(
        "bridge",
        [
            *cov,
            "run",
            "--append",
            f"--data-file={universal_data}",
            "--source=api_logger",
            *django,
            "tests.test_integration_certification",
            *settings,
        ],
    )
    run(
        "maintenance-close",
        [
            *cov,
            "run",
            "--append",
            f"--data-file={universal_data}",
            "--source=api_logger",
            str(Path(__file__).resolve()),
            "maintenance-close",
        ],
    )
    run(
        "universal-json",
        [
            *cov,
            "json",
            f"--data-file={universal_data}",
            "-o",
            str(output / "universal-current-coverage.json"),
        ],
    )
    native = json.loads((output / "native-current-coverage.json").read_text())
    files = {k.replace("\\", "/"): v for k, v in native["files"].items()}
    changed = set()
    for options in (
        ["diff", "--name-only", "--diff-filter=ACMRT", revision],
        ["ls-files", "--others", "--exclude-standard"],
    ):
        names = subprocess.check_output(
            ["git", *options, "--", "drf_api_logger"], cwd=ROOT, text=True
        )
        changed.update(n for n in names.splitlines() if n.endswith(".py"))
    missing = {n: files[n]["missing_lines"] for n in sorted(changed)}
    universal = json.loads((output / "universal-current-coverage.json").read_text())
    status = (
        "passed"
        if not any(missing.values()) and not universal["totals"]["missing_lines"]
        else "failed"
    )
    receipt = {
        "provenance": before,
        "after": hashes(),
        "revision": revision,
        "commands": commands,
        "harness_sha256": sha(Path(__file__)),
        "status": status,
        "modified_native_missing": missing,
        "installed_standalone": standalone_report["package_origins"],
        "artifacts": {
            p.name: sha(p) for p in output.iterdir() if p.suffix in (".json", ".log")
        },
    }
    if receipt["after"] != before:
        raise ValueError("source changed during report generation")
    write(output / "coverage-receipt.json", receipt)
    print(
        json.dumps(
            {
                "status": status,
                "native_modified_missing": missing,
                "universal_missing": universal["totals"]["missing_lines"],
            }
        )
    )
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    main = sub.add_parser("collect")
    main.add_argument("--output", type=Path, required=True)
    main.add_argument("--standalone-python", type=Path, required=True)
    main.add_argument(
        "--reference-revision", default="835dfbc3ac7364429c2a8c554c05ce14b48f6a86"
    )
    sub.add_parser("standalone").add_argument("output", type=Path)
    sub.add_parser("maintenance-close")
    args = parser.parse_args()
    if args.action == "standalone":
        standalone(args.output)
    elif args.action == "maintenance-close":
        maintenance_close()
    else:
        sys.exit(
            collect(
                args.output.resolve(),
                args.standalone_python.resolve(),
                args.reference_revision,
            )
            != "passed"
        )
