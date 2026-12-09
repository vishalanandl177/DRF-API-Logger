"""Native integration remains a validation bridge to existing Django settings."""

from unittest.mock import Mock, patch

from api_logger import CallbackSink, LoggerConfig, get_status, instrument
from django.core.handlers.asgi import ASGIHandler
from django.core.handlers.wsgi import WSGIHandler
from django.test import SimpleTestCase, override_settings

from tests.contract_fixtures import NativeFixture
from tests.test_flag_contracts import BASE


class IntegrationCertification(SimpleTestCase):
    databases = frozenset({"default"})

    def test_native_status_uses_existing_worker_without_starting_universal_delivery(
        self,
    ):
        with override_settings(**BASE):
            for handler in (WSGIHandler(), ASGIHandler()):
                with patch("drf_api_logger.apps.LOGGER_THREAD", None):
                    self.assertEqual(
                        get_status(handler),
                        {
                            "framework": "django",
                            "native": True,
                            "database_worker": False,
                        },
                    )
                worker = Mock()
                worker.get_status.return_value = {"queue_backlog": 7}
                with patch("drf_api_logger.apps.LOGGER_THREAD", worker):
                    self.assertEqual(
                        get_status(handler),
                        {"framework": "django", "native": True, "queue_backlog": 7},
                    )
                worker.get_status.assert_called_once_with()

    def exercise(self, protocol, argument):
        with override_settings(**BASE):
            handler = WSGIHandler() if protocol == "wsgi" else ASGIHandler()
            self.assertIs(instrument(handler), handler)
            args = {
                "framework": "django",
                "protocol": protocol,
                "config": None,
                "sink": None,
            }
            self.assertIs(instrument(handler, **args), handler)
            for bad in (
                {
                    "framework": "flask",
                    "protocol": "asgi" if protocol == "wsgi" else "wsgi",
                    "config": LoggerConfig(enabled=False),
                    "sink": CallbackSink(lambda event: None),
                }[argument],
                "invalid",
            ):
                with self.assertRaises((TypeError, ValueError)):
                    instrument(handler, **{**args, argument: bad})
            self.assertIs(instrument(handler), handler)
            other = WSGIHandler() if protocol == "wsgi" else ASGIHandler()
            self.assertIs(instrument(other), other)
            self.assertIsNot(other, handler)
            f = NativeFixture(self, protocol, {})
            f.request()


for _protocol in ("wsgi", "asgi"):
    for _argument in ("framework", "protocol", "config", "sink"):

        def test(self, protocol=_protocol, argument=_argument):
            self.exercise(protocol, argument)

        test.__name__ = f"test_{_protocol}__{_argument}"
        test.contract = {
            "framework": "django",
            "protocol": _protocol,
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
