"""Every option remains subordinate to the absolute disabled master switch."""

import unittest
from unittest.mock import patch

from contract_fixtures import FrameworkFixture
from test_flag_interactions import LEVELS


class DisabledWorkContracts(unittest.TestCase):
    def exercise(self, framework, field):
        options = {"max_event_bytes": 4096, field: LEVELS[field][1], "enabled": False}
        fixture = FrameworkFixture(framework, options)
        self.addCleanup(fixture.finish)
        self.assertIs(fixture.app, fixture.original)
        with (
            patch(
                "api_logger.asgi.RequestState",
                side_effect=AssertionError("request state allocated"),
            ),
            patch(
                "api_logger.wsgi.RequestState",
                side_effect=AssertionError("request state allocated"),
            ),
            patch.object(
                fixture.runtime, "start", side_effect=AssertionError("worker started")
            ),
            patch.object(
                fixture.runtime, "emit", side_effect=AssertionError("event serialized")
            ),
            patch(
                "api_logger.pipeline.correlation",
                side_effect=AssertionError("IDs inspected/generated"),
            ),
            patch(
                "api_logger.pipeline.evaluate",
                side_effect=AssertionError("policy evaluated"),
            ),
        ):
            fixture.request(
                body=b'{"password":"application-body"}',
                headers={"X-Request-ID": "client-id"},
            )
        self.assertEqual(fixture.events, [])
        self.assertEqual(fixture.contexts, [{}])
        self.assertEqual(fixture.runtime.status()["accepted"], 0)
        self.assertIsNone(fixture.runtime.worker)
        fixture.assert_released(self)


for _framework in ("flask", "fastapi"):
    for _field in LEVELS:

        def test(self, framework=_framework, field=_field):
            self.exercise(framework, field)

        test.__name__ = f"test_{_framework}__{_field}"
        test.contract = {
            "framework": _framework,
            "flag": _field,
            "aspect": "forbidden_work",
        }
        setattr(DisabledWorkContracts, test.__name__, test)
