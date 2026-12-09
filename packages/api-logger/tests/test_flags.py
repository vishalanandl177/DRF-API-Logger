import json
import unittest
from dataclasses import fields
from pathlib import Path
from unittest.mock import patch

from test_core import wait_for

from api_logger import CallbackSink, LoggerConfig
from api_logger.delivery import Runtime
from api_logger.masking import DEFAULT_KEYS
from api_logger.pipeline import RequestState, correlation, selected
from api_logger.policy import evaluate
from api_logger.processing import headers, query


class FlagContracts(unittest.TestCase):
    def test_configuration_inventory_is_complete(self):
        manifest = json.loads(
            Path(__file__).with_name("flag_contracts.json").read_text()
        )
        self.assertEqual(set(manifest), {field.name for field in fields(LoggerConfig)})
        for field in fields(LoggerConfig):
            default = manifest[field.name]["default"]
            self.assertEqual(
                tuple(default) if isinstance(default, list) else default, field.default
            )

    def test_every_scalar_rejects_wrong_type(self):
        for field in fields(LoggerConfig):
            if type(field.default) in (bool, int, float):
                with (
                    self.subTest(field=field.name),
                    self.assertRaises((TypeError, ValueError)),
                ):
                    LoggerConfig(**{field.name: "False"})

    def test_every_positive_limit_rejects_zero_and_negative(self):
        for field in fields(LoggerConfig):
            if type(field.default) is int and field.name not in (
                "max_request_body_bytes",
                "max_response_body_bytes",
            ):
                for bad in (0, -1, True):
                    with (
                        self.subTest(field=field.name, value=bad),
                        self.assertRaises((TypeError, ValueError)),
                    ):
                        LoggerConfig(**{field.name: bad})

    def test_sequences_are_copied_and_wrong_types_rejected(self):
        for field in fields(LoggerConfig):
            if type(field.default) is tuple:
                source = list(field.default)
                config = LoggerConfig(**{field.name: source})
                source.append(999)
                self.assertNotEqual(getattr(config, field.name), source)
                with self.assertRaises((TypeError, ValueError)):
                    LoggerConfig(**{field.name: "not-a-sequence"})

    def test_early_filters_and_sampling_do_not_draw_rng_unnecessarily(self):
        for options, method, path, expected in [
            ({"enabled": False}, "GET", "/", False),
            ({"methods": ["POST"]}, "GET", "/", False),
            ({"exclude_paths": ["/health"]}, "GET", "/health", False),
            ({"exclude_path_prefixes": ["/private/"]}, "GET", "/private/1", False),
            ({"sample_rate": 0}, "GET", "/", False),
            ({"sample_rate": 1}, "GET", "/", True),
            ({"exclude_paths": ["/health"]}, "GET", "/healthy", True),
        ]:
            with patch(
                "api_logger.pipeline.random.random",
                side_effect=AssertionError("unexpected RNG"),
            ):
                self.assertEqual(
                    selected(LoggerConfig(**options), method, path), expected
                )
        with patch("api_logger.pipeline.random.random", return_value=0.5):
            self.assertFalse(selected(LoggerConfig(sample_rate=0.25), "GET", "/"))
            self.assertTrue(selected(LoggerConfig(sample_rate=0.75), "GET", "/"))

    def test_header_budgets_apply_to_correlation_and_preserve_replay(self):
        original = [(b"x-first", b"123"), (b"x-request-id", b"opaque")]
        observed, replay = headers(iter(original), LoggerConfig(max_header_count=1))
        self.assertEqual(list(replay), original)
        self.assertEqual(
            correlation(observed, LoggerConfig(generate_request_id=False)), {}
        )
        observed, replay = headers(iter(original), LoggerConfig(max_header_bytes=2))
        self.assertEqual(observed, [])
        self.assertEqual(list(replay), original)

    def test_correlation_flags_and_traceparent_validation(self):
        with patch(
            "api_logger.pipeline.uuid.uuid4",
            side_effect=AssertionError("unexpected UUID"),
        ):
            self.assertEqual(
                correlation([], LoggerConfig(generate_request_id=False)), {}
            )
            self.assertEqual(
                correlation([], LoggerConfig(enable_correlation=False)), {}
            )
            self.assertEqual(correlation([], LoggerConfig(max_metadata_chars=31)), {})
        self.assertEqual(len(correlation([], LoggerConfig())["request_id"]), 32)
        incoming = [
            ("custom-id", "opaque"),
            ("custom-trace", "trace"),
            ("traceparent", "00-" + "1" * 32 + "-" + "2" * 16 + "-01"),
        ]
        config = LoggerConfig(
            request_id_headers=["custom-id"], trace_id_headers=["custom-trace"]
        )
        self.assertEqual(
            correlation(incoming, config), {"request_id": "opaque", "trace_id": "trace"}
        )
        self.assertEqual(
            correlation(incoming, LoggerConfig(enable_correlation=False)), {}
        )
        self.assertEqual(
            correlation(incoming, LoggerConfig(generate_request_id=False))["trace_id"],
            "1" * 32,
        )
        self.assertEqual(
            correlation(
                [("x-request-id", "bad\r\nid")], LoggerConfig(generate_request_id=False)
            ),
            {},
        )

    def test_query_limits_and_repeated_encoded_secret_keys(self):
        config = LoggerConfig(max_query_bytes=30, max_query_fields=3)
        keys = frozenset(DEFAULT_KEYS)
        result, _reason = query(b"t%6fken=x&token=y&ok=1", config, keys)
        self.assertEqual(
            result,
            [["token", "***FILTERED***"], ["token", "***FILTERED***"], ["ok", "1"]],
        )
        self.assertEqual(query(b"a=1&b=2&c=3&d=4", config, keys)[1], "query_fields")
        self.assertEqual(query(b"a=" + b"x" * 31, config, keys)[1], "query_bytes")

    def test_all_policy_selectors_and_order(self):
        config = LoggerConfig(
            policy={
                "default": {"headers": True},
                "rules": [
                    {
                        "match": {
                            "methods": ["POST"],
                            "routes": ["/items/{id}"],
                            "status_codes": [201],
                            "status_classes": ["2xx"],
                            "path_prefix": "/items/",
                        },
                        "set": {"headers": False, "mask_keys": ["ssn"]},
                    },
                    {
                        "match": {"method": "POST"},
                        "set": {"query": False, "mask_keys": ["account"]},
                    },
                ],
            }
        )
        result = evaluate(config.policy, "POST", "/items/{id}", "/items/1", 201)
        self.assertFalse(result["headers"])
        self.assertFalse(result["query"])
        self.assertEqual(result["mask_keys"], ("ssn", "account"))
        self.assertTrue(evaluate(config.policy, "GET", None, "/", None)["headers"])

    def test_event_flags_and_status_unknown(self):
        events = []
        runtime = Runtime(
            LoggerConfig(
                capture_headers=True,
                capture_query=True,
                capture_client_ip=True,
                capture_request_body=True,
                max_request_body_bytes=0,
                sensitive_keys=["ssn"],
                status_codes=[201],
            ),
            CallbackSink(events.append),
        )
        self.addCleanup(runtime.close)
        runtime.start()
        state = RequestState(
            runtime,
            "wsgi",
            "POST",
            "/private",
            [("ssn", "secret")],
            b"ssn=secret",
            "127.0.0.1",
        )
        state.finish()
        self.assertEqual(runtime.status()["accepted"], 0)
        state = RequestState(
            runtime,
            "wsgi",
            "POST",
            "/private",
            [("ssn", "secret")],
            b"ssn=secret",
            "127.0.0.1",
        )
        state.status_code = 201
        state.finish()
        wait_for(lambda: bool(events))
        self.assertEqual(events[0]["client_ip"], "127.0.0.1")
        self.assertEqual(events[0]["omitted"]["request_body"], "disabled")
        self.assertNotIn("secret", json.dumps(events))

    def test_max_event_bytes_drops_without_leaking_reservation(self):
        runtime = Runtime(
            LoggerConfig(max_event_bytes=8), CallbackSink(lambda event: None)
        )
        self.addCleanup(runtime.close)
        self.assertFalse(runtime.emit({"far_too_large": True}))
        self.assertEqual(runtime.status()["pending_bytes"], 0)
        self.assertEqual(runtime.status()["dropped"], 1)
