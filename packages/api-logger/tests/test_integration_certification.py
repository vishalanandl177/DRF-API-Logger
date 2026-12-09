import asyncio
import unittest
from unittest.mock import patch

from contract_fixtures import FrameworkFixture

from api_logger import (
    CallbackSink,
    LoggerConfig,
    ashutdown,
    get_status,
    instrument,
    shutdown,
)


class IntegrationCertification(unittest.TestCase):
    def exercise(self, framework, argument):
        protocol = "wsgi" if framework == "flask" else "asgi"
        for explicit in (False, True):
            events = []
            sink = CallbackSink(events.append)
            args = (
                {
                    "framework": framework,
                    "protocol": protocol,
                    "config": LoggerConfig(),
                    "sink": sink,
                }
                if explicit
                else {}
            )
            with patch("api_logger.instrumentation.JsonConsoleSink", return_value=sink):
                f = FrameworkFixture(framework, integration=args)
            self.addCleanup(f.finish)
            f.events = events
            f.request()
            self.assertEqual(f.event()["framework"], framework)
            f.assert_released(self)
            self.assertEqual(f.runtime.config, LoggerConfig())
            self.assertIs(instrument(f.original, **args), f.app)
            self.assertIs(instrument(f.app, **args), f.app)
            invalid = {
                "framework": "invalid",
                "protocol": "invalid",
                "config": {},
                "sink": object(),
            }[argument]
            with self.assertRaises((ValueError, TypeError)):
                instrument(f.original, **{**args, argument: invalid})
            f.request()
            f.assert_released(self)
            self.assertEqual(len(events), 2)
            if framework == "fastapi":
                asyncio.run(ashutdown(f.app))
            else:
                shutdown(f.app)
            self.assertEqual(get_status(f.app)["state"], "closed")
            f.finish()
        # Invalid setup on an untouched factory must leave its app usable.
        untouched = FrameworkFixture(framework, instrumented=False)
        self.addCleanup(untouched.finish)
        invalid = {
            "framework": "invalid",
            "protocol": "invalid",
            "config": {},
            "sink": object(),
        }[argument]
        with self.assertRaises((ValueError, TypeError)):
            instrument(untouched.original, **{argument: invalid})
        with self.assertRaises(ValueError):
            get_status(untouched.original)
        untouched.request()


for _framework in ("flask", "fastapi"):
    for _argument in ("framework", "protocol", "config", "sink"):

        def test(self, framework=_framework, argument=_argument):
            self.exercise(framework, argument)

        test.__name__ = f"test_{_framework}__{_argument}"
        test.contract = {
            "framework": _framework,
            "flag": "instrument." + _argument,
            "aspect": "behavior",
            "additional_aspects": [
                "default",
                "invalid_boundary",
                "lifetime",
                "application_invariants",
            ],
        }
        setattr(IntegrationCertification, test.__name__, test)
