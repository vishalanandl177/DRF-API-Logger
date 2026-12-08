"""Build one source-bound platform wheel and record its installed binary digests."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from verification.provenance import hashes


def build(package, output):
    if output.exists():
        raise ValueError("choose a fresh wheel directory")
    output.mkdir(parents=True)
    before = hashes()
    base = ROOT / "packages/api-logger" if package == "api_logger" else ROOT
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--wheel-dir",
            str(output),
            str(base),
        ],
        check=True,
    )
    wheels = list(output.glob("*.whl"))
    if len(wheels) != 1 or before != hashes():
        raise ValueError("wheel did not build from the recorded stable inputs")
    wheel = wheels[0]
    with ZipFile(wheel) as archive:
        binaries = {
            name.removeprefix(package + "/"): hashlib.sha256(
                archive.read(name)
            ).hexdigest()
            for name in archive.namelist()
            if name.startswith(package + "/")
            and (
                Path(name).suffix.lower() in (".so", ".pyd", ".dll", ".dylib")
                or ".so." in Path(name).name
            )
        }
    receipt = {
        "package": package,
        "provenance": before,
        "python": sys.version,
        "wheel": wheel.name,
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "binaries": binaries,
    }
    (output / "receipt.json").write_text(
        json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--package", choices=("drf_api_logger", "api_logger"), required=True
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.package, args.output.resolve())
