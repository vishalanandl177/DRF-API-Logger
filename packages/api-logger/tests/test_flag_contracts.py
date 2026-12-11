"""One observable contract case per universal flag through each real framework."""

import json
import threading
import time
import unittest
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from contract_fixtures import FrameworkFixture, json_body
from native_rejection_examples import native_examples
from test_core import wait_for

from api_logger import (
    CallbackSink,
    LoggerConfig,
    get_context,
    get_status,
    instrument,
    shutdown,
)


class AdapterContracts(unittest.TestCase):
    def fixture(self, framework, options=None, **kwargs):
        fixture = FrameworkFixture(framework, options, **kwargs)
        self.addCleanup(fixture.finish)
        return fixture

    def capture(self, framework, flag):
        field = {
            "capture_headers": "request_headers",
            "capture_query": "query",
            "capture_request_body": "request_body",
            "capture_response_body": "response_body",
            "capture_client_ip": "client_ip",
        }[flag]
        for enabled in (False, True):
            with self.subTest(value=enabled):
                f = self.fixture(framework, {flag: enabled})
                f.request(
                    body=json_body({"password": "fixture-secret", "ok": 1}),
                    path="/echo/1?token=fixture-secret&ok=1",
                    headers={"Authorization": "fixture-secret"},
                )
                event = f.event()
                self.assertEqual(field in event, enabled)
                self.assertNotIn("fixture-secret", json.dumps(event))
                f.assert_released(self)

    def filtering(self, framework, flag):
        options = {
            "enabled": [False, True],
            "methods": [["GET"], ["post"]],
            "status_codes": [[200], [201]],
            "exclude_paths": [["/echo/1"], ["/echo/10"]],
            "exclude_path_prefixes": [["/echo/"], ["/unrelated/"]],
            "sample_rate": [0, 1, 0.25, 0.75],
        }
        for index, value in enumerate(options[flag]):
            with (
                self.subTest(value=value),
                patch("api_logger.pipeline.random.random", return_value=0.5),
            ):
                f = self.fixture(framework, {flag: value})
                f.request()
                wanted = index % 2 == 1
                if wanted:
                    self.assertEqual(f.event()["status_code"], 201)
                else:
                    self.assertEqual(f.runtime.status()["accepted"], 0)
                    self.assertEqual(f.events, [])
                if flag == "enabled" and not value:
                    self.assertFalse(f.runtime.status()["worker_alive"])
                    self.assertIs(f.app, f.original)
                f.assert_released(self)

    def correlation(self, framework, flag):
        if flag == "enable_logging_context":
            for value in (False, True):
                f = self.fixture(framework, {flag: value})
                f.request(headers={"X-Request-ID": "opaque-id"})
                self.assertEqual(
                    f.contexts[-1].get("request_id"), "opaque-id" if value else None
                )
                self.assertEqual(get_context(), {})
                self.assertEqual(f.event()["request_id"], "opaque-id")
            return
        configurations = {
            "enable_correlation": [
                ({"enable_correlation": False}, None),
                ({}, "opaque-id"),
            ],
            "generate_request_id": [
                ({"generate_request_id": False}, None),
                ({}, "generated"),
            ],
            "request_id_headers": [
                ({"request_id_headers": ["X-Second", "X-First"]}, "second")
            ],
            "trace_id_headers": [({"trace_id_headers": ["X-Trace"]}, "custom-trace")],
            "max_metadata_chars": [
                ({"max_metadata_chars": 3, "generate_request_id": False}, None)
            ],
        }
        for config, expected in configurations[flag]:
            f = self.fixture(framework, config)
            headers = {
                "X-Request-ID": "opaque-id",
                "X-First": "first",
                "X-Second": "second",
                "X-Trace": "custom-trace",
            }
            if flag == "generate_request_id":
                headers = {}
            f.request(headers=headers)
            event = f.event()
            actual = event.get(
                "trace_id" if flag == "trace_id_headers" else "request_id"
            )
            if expected == "generated":
                self.assertRegex(actual, r"^[0-9a-f]{32}$")
            else:
                self.assertEqual(actual, expected)
            if flag == "max_metadata_chars":
                self.assertEqual(event["method"], "POS")
                self.assertLessEqual(len(event["route"]), 3)

    def payload_limit(self, framework, flag):
        direction = "request" if "request" in flag else "response"
        for limit in (0, 7, 8, 9):
            with self.subTest(limit=limit):
                f = self.fixture(
                    framework, {"capture_" + direction + "_body": True, flag: limit}
                )
                f.request()
                event = f.event()
                if limit < 8:
                    self.assertEqual(
                        event["omitted"][direction + "_body"],
                        "disabled" if limit == 0 else "oversize",
                    )
                else:
                    self.assertEqual(event[direction + "_body"], {"ok": 1})
                f.assert_released(self)

    def query_limit(self, framework, flag):
        for limit, omitted in ((1, True), (100, False)):
            f = self.fixture(framework, {"capture_query": True, flag: limit})
            f.request(path="/echo/1?a=1&token=private")
            event = f.event()
            if omitted:
                self.assertEqual(
                    event["omitted"]["query"],
                    "query_bytes" if flag == "max_query_bytes" else "query_fields",
                )
            else:
                self.assertEqual(
                    event["query"], [["a", "1"], ["token", "***FILTERED***"]]
                )
            f.assert_released(self)

    def header_limit(self, framework, flag):
        for limit in (1, 4096):
            f = self.fixture(framework, {"capture_headers": True, flag: limit})
            f.request(headers={"X-One": "a", "X-Two": "b"})
            event = f.event()
            if limit == 1:
                expected_count = 1 if flag == "max_header_count" else 0
                self.assertEqual(len(event["request_headers"]), expected_count)
                self.assertEqual(len(event["response_headers"]), expected_count)
            else:
                request = {name.lower(): value for name, value in event["request_headers"]}
                response = {name.lower(): value for name, value in event["response_headers"]}
                self.assertEqual((request["x-one"], request["x-two"]), ("a", "b"))
                self.assertEqual(response["x-visible"], "kept")
                self.assertEqual(response["set-cookie"], "***FILTERED***")
            f.assert_released(self)

    def structure_limit(self, framework, flag):
        for limit, omitted in ((1, True), (20, False)):
            f = self.fixture(framework, {"capture_request_body": True, flag: limit})
            body = {"a": {"b": [1, 2]}}
            f.request(body=json_body(body))
            event = f.event()
            if omitted:
                self.assertEqual(
                    event["omitted"]["request_body"], "invalid_json_or_structure"
                )
            else:
                self.assertEqual(event["request_body"], body)
            f.assert_released(self)

    def sensitive_keys(self, framework):
        for keys in ([], ["private_field"]):
            f = self.fixture(
                framework,
                {
                    "sensitive_keys": keys,
                    "capture_request_body": True,
                    "capture_query": True,
                    "capture_headers": True,
                },
            )
            f.request(
                body=json_body({"private_field": "fixture-only", "accessToken": "body-canary"}),
                path="/echo/1?private_field=fixture-only",
                headers={"Private-Field": "fixture-only"},
            )
            event = f.event()
            self.assertEqual(
                event["request_body"]["private_field"],
                "***FILTERED***" if keys else "fixture-only",
            )
            self.assertNotIn("body-canary", json.dumps(event))
            if keys:
                self.assertNotIn("fixture-only", json.dumps(event))

    def policy(self, framework):
        for allowed in (False, True):
            f = self.fixture(
                framework,
                {
                    "capture_request_body": True,
                    "policy": {
                        "default": {"headers": True},
                        "rules": [
                            {
                                "match": {"method": "POST"},
                                "set": {"log": allowed, "mask_keys": ["account"]},
                            }
                        ],
                    },
                },
            )
            f.request(body=json_body({"account": "fixture-secret"}))
            if allowed:
                self.assertEqual(f.event()["request_body"]["account"], "***FILTERED***")
                self.assertNotIn("request_headers", f.event())
            else:
                self.assertEqual(f.runtime.status()["accepted"], 0)
            f.assert_released(self)

    def retention(self, framework, flag):
        for limit, omitted in ((1, True), (100, False)):
            options = {
                "capture_request_body": True,
                "capture_response_body": flag == "capture_max_buffers",
                flag: limit,
            }
            f = self.fixture(framework, options)
            f.request()
            event = f.event()
            key = "response_body" if flag == "capture_max_buffers" else "request_body"
            if omitted:
                self.assertEqual(
                    event["omitted"][key],
                    "buffer_limit"
                    if flag == "capture_max_buffers"
                    else "capture_budget",
                )
            else:
                self.assertEqual(event[key], {"ok": 1})
            f.assert_released(self)

    def expiry(self, framework):
        for age, expired in ((0.1, True), (10, False)):

            def advance(f):
                f.runtime.maintain(time.monotonic() + 1)

            f = self.fixture(
                framework,
                {
                    "capture_request_body": True,
                    "capture_max_age_seconds": age,
                    "recovery_enabled": False,
                },
                hook=advance,
            )
            f.request()
            if expired:
                self.assertEqual(f.event()["omitted"]["request_body"], "expired")
            else:
                self.assertEqual(f.event()["request_body"], {"ok": 1})
            f.assert_released(self)

    def processing(self, framework):
        for permits in (1, 2):
            f = self.fixture(
                framework,
                {"capture_request_body": True, "processing_concurrency": permits},
            )
            f.runtime.processing.acquire()
            try:
                f.request()
                if permits == 1:
                    self.assertEqual(f.event()["omitted"]["payload"], "processing_busy")
                else:
                    self.assertEqual(f.event()["request_body"], {"ok": 1})
            finally:
                f.runtime.processing.release()
            f.assert_released(self)

    def blocked(self, framework, flag):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def sink(event):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("fixture deadline")

        options = {
            "queue_capacity": 2,
            "max_event_bytes": 512,
            "queue_max_bytes": 4096,
            "flush_timeout_seconds": 0,
        }
        if flag == "queue_max_bytes":
            options.update(queue_capacity=100, queue_max_bytes=512)
        if flag == "sink_stall_seconds":
            options[flag] = 0.001
        f = self.fixture(framework, options, sink=CallbackSink(sink))
        f.request()
        self.assertTrue(entered.wait(1))
        if flag in ("queue_capacity", "queue_max_bytes"):
            for _ in range(3):
                f.request()
            status = f.runtime.status()
            self.assertEqual(
                status["pending_count"], 1 if flag == "queue_max_bytes" else 2
            )
            self.assertGreater(status["dropped"], 0)
            self.assertLessEqual(status["pending_bytes"], options["queue_max_bytes"])
        elif flag == "sink_stall_seconds":
            wait_for(lambda: f.runtime.status()["sink_stalled"])
            self.assertTrue(f.runtime.status()["worker_alive"])
            self.assertEqual(f.runtime.status()["worker_restarts"], 0)
        else:
            before = time.monotonic()
            shutdown(f.app)
            self.assertLess(time.monotonic() - before, 0.5)
            self.assertEqual(f.runtime.status()["unflushed"], 1)
            self.assertTrue(f.runtime.status()["worker_alive"])
        release.set()
        wait_for(lambda: f.runtime.status()["pending_count"] == 0)

    def event_size(self, framework):
        for limit, delivered in ((8, False), (1024, True)):
            f = self.fixture(framework, {"max_event_bytes": limit})
            f.request()
            if delivered:
                self.assertEqual(f.event()["status_code"], 201)
            else:
                self.assertEqual(f.runtime.status()["dropped"], 1)
                self.assertEqual(f.events, [])
            f.assert_released(self)

    def recovery(self, framework, flag):
        if flag == "recovery_enabled":
            for enabled in (False, True):
                attempts = []

                def emit(event, attempts=attempts):
                    attempts.append(event)
                    if len(attempts) == 1:
                        raise RuntimeError("fixture failure")

                f = self.fixture(framework, {flag: enabled}, sink=CallbackSink(emit))
                f.request()
                wait_for(lambda f=f: f.runtime.status()["failed"] == 1)
                with f.runtime.lock:
                    f.runtime.retry_at = 0
                f.request()
                if enabled:
                    wait_for(lambda f=f: f.runtime.status()["delivered"] == 1)
                else:
                    self.assertEqual(f.runtime.status()["dropped"], 1)
                self.assertEqual(len(attempts), 2 if enabled else 1)
            return
        clock = SimpleNamespace(now=100.0)
        clock.monotonic = lambda: clock.now

        def fail(event):
            raise RuntimeError("fixture failure")

        with (
            patch("api_logger.delivery.time", clock),
            patch("api_logger.delivery.random.uniform", return_value=1),
        ):
            f = self.fixture(
                framework,
                {
                    "recovery_initial_backoff_seconds": 0.2,
                    "recovery_max_backoff_seconds": 0.3,
                },
                sink=CallbackSink(fail),
            )
            f.request()
            wait_for(lambda f=f: f.runtime.status()["failed"] == 1)
            self.assertAlmostEqual(f.runtime.retry_at, 100.2)
            clock.now = 101.0
            f.request()
            wait_for(lambda f=f: f.runtime.status()["failed"] == 2)
            self.assertAlmostEqual(f.runtime.retry_at, 101.3)
            f.finish()

    def restart(self, framework, flag):
        def exit_worker(event):
            raise SystemExit("fixture worker exit")

        with patch("api_logger.delivery.coordinator.register"):
            f = self.fixture(
                framework,
                {"worker_restart_limit": 1, "worker_restart_window_seconds": 10},
                sink=CallbackSink(exit_worker),
            )
            for index in range(2):
                with f.runtime.lock:
                    f.runtime.retry_at = 0
                f.request()
                wait_for(lambda: not f.runtime.status()["worker_alive"])
                f.runtime.maintain(100 + index)
            self.assertEqual(f.runtime.status()["worker_restarts"], 1)
            self.assertTrue(f.runtime.status()["recovery_exhausted"])
            f.runtime.maintain(109.9)
            self.assertEqual(f.runtime.status()["worker_restarts"], 1)
            f.runtime.maintain(110.0)
            self.assertEqual(f.runtime.status()["worker_restarts"], 2)
            self.assertTrue(f.runtime.status()["worker_alive"])

    def exercise(self, framework, flag):
        if flag.startswith("capture_") and flag in (
            "capture_headers",
            "capture_query",
            "capture_request_body",
            "capture_response_body",
            "capture_client_ip",
        ):
            return self.capture(framework, flag)
        if flag in (
            "enabled",
            "methods",
            "status_codes",
            "exclude_paths",
            "exclude_path_prefixes",
            "sample_rate",
        ):
            return self.filtering(framework, flag)
        if flag in (
            "enable_correlation",
            "generate_request_id",
            "request_id_headers",
            "trace_id_headers",
            "max_metadata_chars",
            "enable_logging_context",
        ):
            return self.correlation(framework, flag)
        if flag in ("max_request_body_bytes", "max_response_body_bytes"):
            return self.payload_limit(framework, flag)
        if flag in ("max_query_bytes", "max_query_fields"):
            return self.query_limit(framework, flag)
        if flag in ("max_header_count", "max_header_bytes"):
            return self.header_limit(framework, flag)
        if flag in ("max_json_depth", "max_json_nodes"):
            return self.structure_limit(framework, flag)
        if flag in ("capture_budget_bytes", "capture_max_buffers"):
            return self.retention(framework, flag)
        if flag in (
            "queue_capacity",
            "queue_max_bytes",
            "sink_stall_seconds",
            "flush_timeout_seconds",
        ):
            return self.blocked(framework, flag)
        if flag in (
            "recovery_enabled",
            "recovery_initial_backoff_seconds",
            "recovery_max_backoff_seconds",
        ):
            return self.recovery(framework, flag)
        if flag in ("worker_restart_limit", "worker_restart_window_seconds"):
            return self.restart(framework, flag)
        return {
            "sensitive_keys": self.sensitive_keys,
            "policy": self.policy,
            "capture_max_age_seconds": self.expiry,
            "processing_concurrency": self.processing,
            "max_event_bytes": self.event_size,
        }[flag](framework)


def add_contract(framework, flag):
    def test(self):
        self.exercise(framework, flag)

    test.__name__ = f"test_{framework}__{flag}"
    test.contract = {"framework": framework, "flag": flag, "aspect": "adapter_behavior"}
    setattr(AdapterContracts, test.__name__, test)


for _framework in ("flask", "fastapi"):
    for _field in fields(LoggerConfig):
        add_contract(_framework, _field.name)


class UnsupportedNativeOptions(unittest.TestCase):
    def rejected(self, framework, flag, value):
        f = FrameworkFixture(framework, instrumented=False)
        self.addCleanup(f.finish)
        with self.assertRaisesRegex(TypeError, f"unexpected keyword argument '{flag}'"):
            instrument(f.original, config=LoggerConfig(**{flag: value}))
        f.request()
        self.assertEqual(f.events, [])
        with self.assertRaisesRegex(ValueError, "has not been instrumented"):
            get_status(f.original)


def add_rejection(framework, flag, member=None, value=True):
    path = flag if member is None else flag + "." + member

    def test(self):
        self.rejected(framework, flag, value)

    test.__name__ = f"test_{framework}__" + path.replace("[]", "").replace(".", "__")
    test.contract = {
        "framework": framework,
        "flag": path,
        "aspect": "unsupported_rejection",
    }
    setattr(UnsupportedNativeOptions, test.__name__, test)


_native = Path(__file__).resolve().parents[3] / "tests" / "flag_contracts.json"
if _native.exists():
    _contracts = json.loads(_native.read_text(encoding="utf-8"))
    _examples = native_examples()
    for _framework in ("flask", "fastapi"):
        for _flag in _contracts:
            add_rejection(_framework, _flag)
            for _member, _value in _examples.get(_flag, {}).items():
                add_rejection(_framework, _flag, _member, _value)
