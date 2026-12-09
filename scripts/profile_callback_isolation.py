"""Measure CPU-bound and GIL-holding synthetic sinks in disposable HTTP servers.

These diagnostic profiles expose scheduling limits, not throughput acceptance.
Every blocking callback has a fixed 20ms bound and the server process is owned
and terminated by the existing benchmark harness.
"""

import argparse
import ctypes
import hashlib
import json
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import benchmark_frameworks as http
from verification.provenance import hashes


def gil_pause():
    # PyDLL deliberately keeps the GIL. CDLL would test a different workload.
    if sys.platform == "win32":
        pause = ctypes.PyDLL("kernel32").Sleep
        pause.argtypes, pause.restype = [ctypes.c_ulong], None
        pause(20)
    else:
        pause = ctypes.PyDLL(None).usleep
        pause.argtypes, pause.restype = [ctypes.c_uint], ctypes.c_int
        pause(20000)


def serve():
    original_output, original_control = http.Probe.before_output, http.Probe.control

    def before_output(self):
        original_output(self)
        if self.fault == "cpu":
            deadline = time.thread_time() + 0.02
            while time.thread_time() < deadline:
                pass
        elif self.fault == "gil":
            gil_pause()

    def control(self, path):
        action = path.rsplit("/", 1)[-1]
        if action in ("cpu", "gil"):
            self.arm(action)
        return original_control(self, path)

    http.Probe.before_output, http.Probe.control = before_output, control
    http.main()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=500)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--server-cpus", type=int, nargs="+", default=[4])
    parser.add_argument("--client-cpu", type=int, default=6)
    parser.add_argument("--wsgi-threads", type=int, default=4)
    parser.add_argument("--output", default="build/callback-isolation.json")
    args = parser.parse_args()
    if min(args.requests, args.concurrency, args.wsgi_threads) < 1:
        parser.error("counts must be positive")
    import psutil

    psutil.Process().cpu_affinity([args.client_cpu])
    http.__file__ = __file__
    result = {
        "provenance": hashes(),
        "configuration": vars(args),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "harness_sha256": hashlib.sha256(
            Path(__file__).read_bytes()
            + (ROOT / "scripts/benchmark_frameworks.py").read_bytes()
        ).hexdigest(),
        "callback_seconds": 0.02,
        "runs": [],
        "interpretation": "diagnostic scheduling profiles; no claim of arbitrary callback isolation",
    }
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    for framework in ("django", "flask", "fastapi"):
        with http.server(framework, "metadata", args, faults=True) as (port, process):
            http.load(port, "tiny", 100, args.concurrency)
            for phase in ("healthy", "cpu", "healthy", "gil", "healthy"):
                http.control(port, phase)
                if phase == "healthy":
                    time.sleep(0.3)
                row = http.measure(
                    port, process, "tiny", args.requests, args.concurrency
                )
                row.update(framework=framework, phase=phase)
                result["runs"].append(row)
                output.write_text(json.dumps(result, indent=2), encoding="utf-8")
                print(
                    framework,
                    phase,
                    round(row["rps"]),
                    "errors",
                    len(row["errors"]),
                    flush=True,
                )
                if row["errors"]:
                    raise RuntimeError("callback profile changed HTTP responses")
                status = row["after"]["logger"]
                if framework != "django" and (
                    status["pending_count"] > 64 or status["pending_bytes"] > 1048576
                ):
                    raise RuntimeError("callback profile exceeded queue bounds")
            result["runs"].append(
                {
                    "framework": framework,
                    "phase": "close",
                    "close": http.control(port, "close"),
                }
            )
            output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    if hashes()["source_sha256"] != result["provenance"]["source_sha256"]:
        raise RuntimeError("runtime source changed during profile")


if __name__ == "__main__":
    serve() if "--serve" in sys.argv else main()
