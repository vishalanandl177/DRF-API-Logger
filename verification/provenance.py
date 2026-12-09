"""Shared provenance inputs for execution and matrix reports."""

import hashlib
import json
import os
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = {
    "native": ROOT / "tests/flag_contracts.json",
    "universal": ROOT / "packages/api-logger/tests/flag_contracts.json",
    "integration": ROOT / "verification/integration_contracts.json",
}
INTERACTIONS = ROOT / "verification/interaction_contracts.json"


def digest(paths):
    return hashlib.sha256(
        b"".join(
            path.relative_to(ROOT).as_posix().encode()
            + b"\0"
            + path.read_bytes()
            + b"\0"
            for path in sorted(
                set(paths), key=lambda path: path.relative_to(ROOT).as_posix()
            )
        )
    ).hexdigest()


def hashes():
    native_inputs = [
        p
        for folder in (ROOT / "drf_api_logger", ROOT / "packages/api-logger/src")
        for p in folder.rglob("*")
        if p.suffix in {".c", ".cc", ".cpp", ".h", ".hpp", ".pyx", ".pxd", ".rs"}
    ]
    if native_inputs:
        native_inputs.extend(
            p
            for name in (
                "packages/api-logger/pyproject.toml",
                "packages/api-logger/setup.py",
                "packages/api-logger/Cargo.toml",
                "setup.py",
                "pyproject.toml",
            )
            if (p := ROOT / name).is_file()
        )
    return {
        "source_sha256": digest(
            list((ROOT / "drf_api_logger").rglob("*.py"))
            + list((ROOT / "packages/api-logger/src").rglob("*.py"))
            + native_inputs
        ),
        "tests_sha256": digest(
            list((ROOT / "verification").rglob("*.py"))
            + list((ROOT / "tests").glob("*.py"))
            + list((ROOT / "packages/api-logger/tests").glob("*.py"))
            + list((ROOT / "scripts").glob("*flag*.py"))
            + list((ROOT / "scripts").glob("certify*.py"))
        ),
        "contracts_sha256": digest([*MANIFESTS.values(), INTERACTIONS]),
    }


def installed_identity(package, actual, checkout, provenance):
    def tree(folder):
        return {
            p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*.py")
        }

    def binary_name(name):
        return (
            Path(name).suffix.lower() in (".so", ".pyd", ".dll", ".dylib")
            or ".so." in Path(name).name
        )

    binaries = {
        p.relative_to(actual).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in actual.rglob("*")
        if p.is_file() and binary_name(p.name)
    }
    identity = {
        "path": str(actual),
        "matches_checkout": tree(actual) == tree(checkout),
        "binaries": binaries,
    }
    variable = package.upper() + "_CERTIFICATION_WHEEL_RECEIPT"
    if binaries or os.environ.get(variable):
        if not os.environ.get(variable):
            identity.update(
                matches_checkout=False,
                problem="unbound installed binary; missing " + variable,
            )
            return identity
        receipt_path = Path(os.environ[variable]).resolve()
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        wheel = receipt_path.parent / receipt["wheel"]
        wheel_sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
        with ZipFile(wheel) as archive:
            packaged = {
                n.removeprefix(package + "/"): hashlib.sha256(
                    archive.read(n)
                ).hexdigest()
                for n in archive.namelist()
                if n.startswith(package + "/") and binary_name(n)
            }
        identity.update(
            wheel_sha256=wheel_sha,
            wheel_receipt_sha256=hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        )
        identity["matches_checkout"] &= (
            receipt["package"] == package
            and receipt["provenance"] == provenance
            and receipt["wheel_sha256"] == wheel_sha
            and packaged == binaries == receipt["binaries"]
        )
    return identity


def benchmark_digest(system):
    """Read the legacy benchmark hash using the recorded OS's path separators."""
    paths = sorted((ROOT / "drf_api_logger").rglob("*.py")) + sorted(
        (ROOT / "packages/api-logger/src").rglob("*.py")
    )

    def name(path):
        relative = path.relative_to(ROOT).as_posix()
        return relative.replace("/", "\\") if system.startswith("Windows") else relative

    return hashlib.sha256(
        b"".join(name(path).encode() + path.read_bytes() for path in paths)
    ).hexdigest()
