"""Record the complete imported logger components for native migration requalification."""

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import benchmark_frameworks as http
from scripts.benchmark_native_migration import native_hash
from verification.provenance import hashes


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def probe(protocol, mode, folder):
    """Exercise both native handlers, real feature dependencies, and terminal accounting."""
    probe = http.Probe()
    http.django_app(mode, probe, str(folder / "scope.sqlite3"), False, protocol)
    from django.test import AsyncClient, Client

    async def async_requests():
        client = AsyncClient(SERVER_NAME="127.0.0.1")
        return await client.get("/items/42"), await client.post(
            "/items/42", http.BODY, content_type="application/json"
        )

    if protocol == "asgi":
        responses = asyncio.run(async_requests())
    else:
        client = Client()
        responses = (
            client.get("/items/42"),
            client.post("/items/42", http.BODY, content_type="application/json"),
        )
    if [r.status_code for r in responses] != [200, 200] or [
        r.json() for r in responses
    ] != [http.TINY, http.PAYLOAD]:
        raise RuntimeError("component probe returned incorrect responses")
    if mode == "database":
        deadline = time.monotonic() + 5
        while probe.control("/flush")["logger"]["inserted_count"] < 2:
            if time.monotonic() >= deadline:
                raise RuntimeError("component database probe did not drain")
            time.sleep(0.01)
    elif probe.health()["sink"]["successes"] != 2:
        raise RuntimeError("component signal probe did not deliver")
    probe.control("/close")
    from drf_api_logger.compatibility import matches_sensitive_key

    modules = {}
    for name, module in sys.modules.copy().items():
        package = name.partition(".")[0]
        if package not in ("api_logger", "drf_api_logger") or not getattr(
            module, "__file__", None
        ):
            continue
        installed = Path(module.__file__).resolve()
        root = Path(sys.modules[package].__file__).resolve().parent
        rel = installed.relative_to(root)
        checkout = (
            ROOT
            / (
                "packages/api-logger/src/api_logger"
                if package == "api_logger"
                else package
            )
            / rel
        )
        if not checkout.is_file() or file_hash(installed) != file_hash(checkout):
            raise ValueError(f"{name} differs from checkout")
        modules[name] = file_hash(installed)
    return {
        "loaded_modules": modules,
        "sensitive_helper": matches_sensitive_key.__module__,
    }


def capture(output):
    provenance = hashes()
    cases = {}
    for protocol in ("wsgi", "asgi"):
        for mode in ("metadata", "database"):
            with tempfile.TemporaryDirectory() as temp:
                data = subprocess.check_output(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "probe",
                        protocol,
                        mode,
                        temp,
                    ],
                    cwd=ROOT,
                )
            cases[protocol + "/" + mode] = json.loads(data)
    if hashes() != provenance:
        raise ValueError("source changed during component check")
    record = {
        "provenance": provenance,
        "native_sha256": native_hash(ROOT),
        "scenarios": cases,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "versions": {
            p: importlib.metadata.version(p)
            for p in (
                "django",
                "djangorestframework",
                "uvicorn",
                "waitress",
                "psutil",
                "asgiref",
                "sqlparse",
            )
        },
        "harnesses": {
            n: file_hash(ROOT / "scripts" / n)
            for n in (
                "benchmark_frameworks.py",
                "benchmark_native_migration.py",
                "reference_component_scope.py",
            )
        },
    }
    if output.exists():
        raise ValueError("choose a new scope output path")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def compare(old, new):
    first, second = (
        json.loads(path.read_text(encoding="utf-8")) for path in (old, new)
    )
    different = [
        k
        for k in (
            "native_sha256",
            "platform",
            "python",
            "versions",
            "harnesses",
            "scenarios",
        )
        if first[k] != second[k]
    ]
    return {
        "measured_source": first["provenance"]["source_sha256"],
        "candidate_source": second["provenance"]["source_sha256"],
        "measured_scope_sha256": file_hash(old),
        "candidate_scope_sha256": file_hash(new),
        "differences": different,
        "native_measurements_applicable": not different,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("capture").add_argument("output", type=Path)
    audit = sub.add_parser("compare")
    audit.add_argument("original", type=Path)
    audit.add_argument("candidate", type=Path)
    run = sub.add_parser("probe")
    run.add_argument("protocol", choices=("asgi", "wsgi"))
    run.add_argument("mode", choices=("metadata", "database"))
    run.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.action == "capture":
        capture(args.output)
    elif args.action == "probe":
        print(json.dumps(probe(args.protocol, args.mode, args.folder)))
    else:
        result = compare(args.original, args.candidate)
        print(json.dumps(result, indent=2))
        sys.exit(not result["native_measurements_applicable"])
