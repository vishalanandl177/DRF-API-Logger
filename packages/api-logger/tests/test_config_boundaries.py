"""Per-field setup, default, and immutable-lifetime contracts on real apps."""

import unittest
from dataclasses import FrozenInstanceError, fields

from contract_fixtures import FrameworkFixture

from api_logger import LoggerConfig, instrument
from api_logger.pipeline import correlation


class ConfigBoundaries(unittest.TestCase):
    def test_sensitive_headers_cannot_supply_correlation_ids(self):
        for option in ("request_id_headers", "trace_id_headers"):
            for header in ("Authorization", "xApiKey", "X-Tenant-Credential"):
                with self.subTest(option=option, header=header):
                    config = LoggerConfig(sensitive_keys=("tenant_credential",), **{option: (header, "X-Safe")})
                    self.assertEqual(getattr(config, option), (header, "X-Safe"))
                    ids = correlation([(header, "hidden"), ("X-Safe", "safe")], config)
                    self.assertEqual(ids["request_id" if option == "request_id_headers" else "trace_id"], "safe")

    def test_route_mask_cannot_be_a_trace_id_source(self):
        config = LoggerConfig(trace_id_headers=("Private-Field",), policy={
            "rules": [{"match": {"method": "GET"}, "set": {"mask_keys": ["privateField"]}}]
        })
        self.assertNotIn("trace_id", correlation([("Private-Field", "hidden")], config))

    def default(self, framework, field):
        events = []
        for options in ({}, {field.name: field.default}):
            fixture = FrameworkFixture(framework, options)
            try:
                fixture.request(headers={"X-Request-ID": "fixed-contract-id"})
                event = fixture.event().copy()
                # Time is measured per request; the rest must be identical.
                for key in ("duration_seconds", "response_start_seconds", "timestamp"):
                    event.pop(key, None)
                events.append(event)
                fixture.assert_released(self)
            finally:
                fixture.finish()
        self.assertEqual(events[0], events[1])

    def lifetime(self, framework, field):
        fixture = FrameworkFixture(framework)
        try:
            fixture.request()
            fixture.event()
            with self.assertRaises(FrozenInstanceError):
                setattr(fixture.config, field.name, object())
            self.assertIs(
                instrument(fixture.app, config=fixture.config, sink=fixture.sink),
                fixture.app,
            )
            fixture.request()
            fixture.assert_released(self)
            self.assertEqual(len(fixture.events), 2)
        finally:
            fixture.finish()

    def invalid_boundary(self, framework, field):
        fixture = FrameworkFixture(framework, instrumented=False)
        try:
            invalid = [object()]
            if type(field.default) is int:
                invalid += [-1, True]
                if field.name not in (
                    "max_request_body_bytes",
                    "max_response_body_bytes",
                ):
                    invalid.append(0)
            elif type(field.default) is float:
                invalid += [float("nan"), float("inf"), -1, True]
                if field.name == "sample_rate":
                    invalid.append(1.00001)
            elif type(field.default) is tuple:
                invalid += ["wrong", [None]]
            elif type(field.default) is bool:
                invalid += [0, 1, "False", None]
            for value in invalid:
                with (
                    self.subTest(value=repr(value)),
                    self.assertRaises((TypeError, ValueError)),
                ):
                    instrument(fixture.app, config=LoggerConfig(**{field.name: value}))
            fixture.request()
            self.assertEqual(fixture.events, [])
        finally:
            fixture.finish()


def add_case(framework, field, aspect):
    def test(self):
        getattr(self, aspect)(framework, field)

    test.__name__ = f"test_{framework}__{field.name}__{aspect}"
    test.contract = {
        "framework": framework,
        "flag": field.name,
        "aspect": aspect,
        "additional_aspects": ["application_invariants"] if aspect == "default" else [],
    }
    setattr(ConfigBoundaries, test.__name__, test)


for _framework in ("flask", "fastapi"):
    for _field in fields(LoggerConfig):
        for _aspect in ("default", "lifetime", "invalid_boundary"):
            add_case(_framework, _field, _aspect)
