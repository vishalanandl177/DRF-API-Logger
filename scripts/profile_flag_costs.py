"""Real HTTP CPU/RSS/allocation profiles for every top-level supported flag.

Profiles use explicit prerequisite settings and fresh servers. They quantify
representative active configurations, not every value or combination, and do
not replace the paired throughput/latency acceptance suites.
"""

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import sys
import time
import tracemalloc
from dataclasses import fields, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from api_logger import LoggerConfig

from scripts import benchmark_frameworks as http
from verification.provenance import hashes

CALLBACKS = "scripts.profile_flag_costs."


def trace():
    return "profile-trace"


def context(request, **kwargs):
    return {"actor_id": "profile-actor", "is_sensitive_route": True}


def policy(context):
    return {"headers": False, "reason": "profile"}


def transform(event):
    return event


def profiles():
    universal = {
        field.name: not field.default
        for field in fields(LoggerConfig)
        if type(field.default) is bool
    }
    universal.update(
        max_query_bytes=16,
        max_query_fields=1,
        max_request_body_bytes=512,
        max_response_body_bytes=512,
        sensitive_keys=["padding"],
        sample_rate=0.5,
        exclude_paths=["/excluded"],
        exclude_path_prefixes=["/excluded/"],
        methods=["POST"],
        status_codes=[200],
        request_id_headers=["X-Request-ID"],
        trace_id_headers=["X-Profile-Trace"],
        max_header_count=2,
        max_header_bytes=48,
        max_metadata_chars=32,
        max_json_depth=1,
        max_json_nodes=8,
        queue_capacity=32,
        queue_max_bytes=262144,
        capture_budget_bytes=8192,
        capture_max_age_seconds=0.01,
        capture_max_buffers=2,
        processing_concurrency=1,
        max_event_bytes=4096,
        flush_timeout_seconds=0.05,
        recovery_initial_backoff_seconds=0.02,
        recovery_max_backoff_seconds=0.1,
        worker_restart_limit=1,
        worker_restart_window_seconds=1.0,
        sink_stall_seconds=0.05,
        policy={
            "rules": [{"match": {"methods": ["POST"]}, "set": {"reason": "profile"}}]
        },
    )
    native = {
        "API_METRICS_ENABLED": True,
        "CONTENT_TYPES": ["text/plain"],
        "CORRELATION_CONTEXT_FUNC": CALLBACKS + "context",
        "CORRELATION_REQUEST_ID_HEADERS": ["X-Request-ID"],
        "CORRELATION_TRACE_ID_HEADERS": ["X-Profile-Trace"],
        "CUSTOM_HANDLER": CALLBACKS + "transform",
        "DATABASE": True,
        "DEFAULT_DATABASE": "default",
        "ENABLE_CORRELATION": True,
        "ENABLE_LOGGING_CONTEXT": True,
        "ENABLE_PROFILING": True,
        "ENABLE_TRACING": True,
        "EXCLUDE_KEYS": ["padding"],
        "MAX_REQUEST_BODY_SIZE": 512,
        "MAX_RESPONSE_BODY_SIZE": 512,
        "METHODS": ["POST"],
        "METRICS_ENABLED": True,
        "METRICS_EXPORTER": "prometheus",
        "METRICS_GROUPS": ["logger", "pipeline", "api", "profiling", "security"],
        "METRICS_HISTOGRAM_BUCKETS_SECONDS": [0.001, 0.01, 0.1],
        "METRICS_LABELS": ["method", "route", "status_class"],
        "METRICS_MAX_LABEL_LENGTH": 16,
        "METRICS_PROMETHEUS_ENDPOINT_ENABLED": True,
        "METRICS_PROMETHEUS_ENDPOINT_PATH": "profile-metrics/",
        "METRICS_PROMETHEUS_NAMESPACE": "certification",
        "METRICS_SIZE_BUCKETS_BYTES": [1024, 4096, 65536],
        "PATH_TYPE": "FULL_PATH",
        "POLICY": {"rules": [{"methods": ["POST"], "headers": False}]},
        "POLICY_FUNC": CALLBACKS + "policy",
        "PROFILING_SAMPLE_RATE": 0.5,
        "PROFILING_SQL_TRACKING": True,
        "SECURITY_ACTOR_TRACKING": {"enabled": True, "include_ip": True},
        "SECURITY_BODY_INSPECTION": {
            "enabled": True,
            "inspect_request_body": True,
            "inspect_response_body": True,
            "max_body_bytes": 2048,
        },
        "SECURITY_CONTEXT_GETTER": CALLBACKS + "context",
        "SECURITY_METRICS_ENABLED": True,
        "SECURITY_RULES": {},
        "SECURITY_WINDOW_SECONDS": 10,
        "SECURITY_MODE": "detect",
        "SIGNAL": True,
        "SKIP_NAMESPACE": ["excluded"],
        "SKIP_URL_NAME": ["excluded"],
        "SLOW_API_ABOVE": 0.001,
        "STATUS_CODES": [200],
        "TIMEDELTA": 330,
        "TRACING_FUNC": CALLBACKS + "trace",
        "TRACING_ID_HEADER_NAME": "X-Request-ID",
    }
    native = {"DRF_API_LOGGER_" + key: value for key, value in native.items()}
    native.update(
        DRF_LOGGER_INTERVAL=1,
        DRF_LOGGER_QUEUE_MAX_SIZE=10,
        DRF_LOGGER_QUEUE_MAX_BYTES=262144,
        DRF_LOGGER_RECOVERY_ENABLED=True,
    )
    expected_native = set(json.loads((ROOT / "tests/flag_contracts.json").read_text()))
    if set(native) != expected_native or set(universal) != {
        f.name for f in fields(LoggerConfig)
    }:
        raise RuntimeError("resource profile inventory does not match public flags")
    result = []
    for framework in ("django", "flask", "fastapi"):
        result.append(
            {
                "framework": framework,
                "flag": "baseline",
                "options": {},
                "mode": "baseline",
                "cost": "application baseline",
            }
        )
        values = native if framework == "django" else universal
        for flag, value in sorted(values.items()):
            options, mode, cost = {}, "metadata", "request metadata/filtering"
            if framework == "django":
                if "METRICS" in flag or "SECURITY" in flag:
                    options.update(
                        DRF_API_LOGGER_METRICS_ENABLED=True,
                        DRF_API_LOGGER_API_METRICS_ENABLED=True,
                        DRF_API_LOGGER_SECURITY_METRICS_ENABLED=True,
                    )
                    cost = "metrics/security request work and bounded state"
                if "PROFILING" in flag:
                    options.update(
                        DRF_API_LOGGER_ENABLE_PROFILING=True,
                        DRF_API_LOGGER_PROFILING_SQL_TRACKING=True,
                    )
                    cost = "SQL profiling and request work"
                if "TRACING" in flag:
                    options["DRF_API_LOGGER_ENABLE_TRACING"] = True
                if flag in (
                    "DRF_API_LOGGER_DATABASE",
                    "DRF_API_LOGGER_DEFAULT_DATABASE",
                    "DRF_API_LOGGER_CUSTOM_HANDLER",
                ) or flag.startswith("DRF_LOGGER_"):
                    mode, cost = (
                        "database",
                        "database worker/lifecycle; handler remains synchronous",
                    )
                if any(
                    name in flag
                    for name in (
                        "MAX_REQUEST_BODY",
                        "MAX_RESPONSE_BODY",
                        "EXCLUDE_KEYS",
                    )
                ):
                    mode, cost = "capture", "capture/masking"
            else:
                if flag.startswith("max_json_") or flag in (
                    "capture_budget_bytes",
                    "capture_max_age_seconds",
                    "capture_max_buffers",
                    "sensitive_keys",
                    "processing_concurrency",
                ):
                    options.update(
                        capture_request_body=True, capture_response_body=True
                    )
                    cost = "bounded capture/masking"
                if flag in ("max_request_body_bytes", "max_response_body_bytes"):
                    options[
                        "capture_request_body"
                        if "request" in flag
                        else "capture_response_body"
                    ] = True
                    cost = "bounded body capture"
                if flag in (
                    "capture_headers",
                    "capture_query",
                    "capture_request_body",
                    "capture_response_body",
                    "capture_client_ip",
                ):
                    cost = "optional capture"
                if flag in ("max_header_bytes", "max_header_count"):
                    options["capture_headers"] = True
                    cost = "bounded header observation"
                if flag in ("max_query_bytes", "max_query_fields"):
                    options["capture_query"] = True
                    cost = "bounded query parsing"
                if flag == "recovery_max_backoff_seconds":
                    options["recovery_initial_backoff_seconds"] = 0.02
                if flag.startswith(("queue_", "recovery_", "worker_")) or flag in (
                    "flush_timeout_seconds",
                    "sink_stall_seconds",
                    "max_event_bytes",
                ):
                    cost = "bounded delivery/lifecycle"
            options[flag] = value
            if framework != "django":
                LoggerConfig(**options)  # validate before launching a measured child
            result.append(
                {
                    "framework": framework,
                    "flag": flag,
                    "options": options,
                    "mode": mode,
                    "cost": cost,
                }
            )
    return result


def serve():
    profile = json.loads(os.environ["API_LOGGER_COST_PROFILE"])
    original_config = http.universal_config
    http.universal_config = lambda mode, faults: replace(
        original_config(mode, faults), **profile["options"]
    )
    if profile["framework"] == "django":
        from django.conf import LazySettings

        configure = LazySettings.configure

        def configured(self, *args, **kwargs):
            return configure(self, *args, **{**kwargs, **profile["options"]})

        LazySettings.configure = configured
        original_app = http.django_app

        def django_app(*args, **kwargs):
            app = original_app(*args, **kwargs)
            if "PROFILING" in profile["flag"]:
                from django.db import connection

                view = http.urlpatterns[0].callback.view_class
                original_post = view.post

                def post(self, *args, **kwargs):
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT 1")
                        cursor.fetchone()
                    return original_post(self, *args, **kwargs)

                view.post = post
            return app

        http.django_app = django_app
    original_control = http.Probe.control

    def control(self, path):
        action = path.rsplit("/", 1)[-1]
        if action == "allocation-start":
            tracemalloc.start()
            tracemalloc.reset_peak()
            return {"allocation_start": tracemalloc.get_traced_memory()[0]}
        if action == "allocation-stop":
            current, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            return {"allocation_current": current, "allocation_peak": peak}
        return original_control(self, path)

    http.Probe.control = control
    http.main()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=1000)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--server-cpus", type=int, nargs="+", default=[4])
    parser.add_argument("--client-cpu", type=int, default=6)
    parser.add_argument("--wsgi-threads", type=int, default=1)
    parser.add_argument("--django-protocol", choices=("wsgi", "asgi"), default="wsgi")
    parser.add_argument(
        "--frameworks",
        nargs="+",
        choices=("django", "flask", "fastapi"),
        default=["django", "flask", "fastapi"],
    )
    parser.add_argument("--output", default="build/flag-cost-profiles.json")
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args()
    if min(args.requests, args.concurrency, args.wsgi_threads) < 1:
        parser.error("counts must be positive")
    import psutil

    psutil.Process().cpu_affinity([args.client_cpu])
    http.__file__ = __file__
    inventory = profiles()
    selected = [
        p
        for p in inventory
        if p["framework"] in args.frameworks
        and (not args.only or p["flag"] in args.only)
    ]
    if not selected:
        parser.error("no profile matches --only")
    result = {
        "provenance": hashes(),
        "configuration": vars(args),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "versions": {
            name: importlib.metadata.version(name)
            for name in (
                "django",
                "djangorestframework",
                "flask",
                "fastapi",
                "uvicorn",
                "waitress",
                "prometheus-client",
                "psutil",
            )
        },
        "inventory": inventory,
        "runs": [],
        "harness_sha256": hashlib.sha256(
            Path(__file__).read_bytes()
            + (ROOT / "scripts/benchmark_frameworks.py").read_bytes()
        ).hexdigest(),
        "interpretation": "diagnostic active-configuration costs; SQL profiling includes SELECT 1; allocation probe includes framework and transport allocations",
    }
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    original_request = http.http.client.HTTPConnection.request

    def request(self, method, url, body=None, headers=None, **kwargs):
        if url.startswith("/items/"):
            url += "?password=" + http.SECRET + "&ok=1"
            headers = {**(headers or {}), "X-Profile-Trace": "profile-trace"}
        return original_request(
            self, method, url, body=body, headers=headers or {}, **kwargs
        )

    http.http.client.HTTPConnection.request = request
    for profile in selected:
        os.environ["API_LOGGER_COST_PROFILE"] = json.dumps(profile)
        startup = time.perf_counter()
        with http.server(profile["framework"], profile["mode"], args) as (
            port,
            process,
        ):
            startup = time.perf_counter() - startup
            warmup = http.load(port, "json1k", 100, args.concurrency)
            row = http.measure(port, process, "json1k", args.requests, args.concurrency)
            http.control(port, "flush")
            allocation_start = http.control(port, "allocation-start")
            allocation_load = http.load(port, "json1k", 20, 1)
            allocation = http.control(port, "allocation-stop")
            row.update(
                profile=profile,
                startup_seconds=startup,
                allocation={**allocation_start, **allocation},
            )
            row["close"] = http.control(port, "close")
            result["runs"].append(row)
            output.write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(profile["framework"], profile["flag"], round(row["rps"]), flush=True)
            if warmup["errors"] or row["errors"] or allocation_load["errors"]:
                raise RuntimeError("flag profile changed application response")
            if row["close"].get("sink", {}).get("privacy_leaks"):
                raise RuntimeError("flag profile leaked a synthetic fixture secret")
    if hashes()["source_sha256"] != result["provenance"]["source_sha256"]:
        raise RuntimeError("runtime source changed during profile")


if __name__ == "__main__":
    serve() if "--serve" in sys.argv else main()
