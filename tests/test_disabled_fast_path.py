"""Avoid repeated master-switch lookup without caching live metrics settings."""

from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.test import RequestFactory, SimpleTestCase, override_settings

from drf_api_logger.metrics import settings as metrics_settings
from drf_api_logger.middleware.api_logger_middleware import APILoggerMiddleware


@override_settings(DRF_API_LOGGER_DATABASE=False, DRF_API_LOGGER_SIGNAL=False)
class DisabledFastPath(SimpleTestCase):
    @override_settings(DRF_API_LOGGER_METRICS_ENABLED=False)
    def test_disabled_wsgi_and_asgi_read_master_once_without_feature_checks(self):
        response = object()

        async def async_response(request):
            return response

        for handler in (lambda request: response, async_response):
            middleware = APILoggerMiddleware(handler)
            request = RequestFactory().get("/disabled")
            with (
                self.subTest(async_mode=middleware.async_mode),
                patch.object(
                    metrics_settings,
                    "metrics_enabled",
                    wraps=metrics_settings.metrics_enabled,
                ) as master,
                patch.object(
                    metrics_settings,
                    "request_metrics_enabled",
                    side_effect=AssertionError("request metrics were inspected"),
                ),
                patch.object(
                    metrics_settings,
                    "profiling_metrics_enabled",
                    side_effect=AssertionError("profiling metrics were inspected"),
                ),
            ):
                result = (
                    async_to_sync(middleware.__acall__)(request)
                    if middleware.async_mode
                    else middleware(request)
                )
                self.assertIs(result, response)
                master.assert_called_once_with()

    def test_existing_instance_observes_master_and_feature_changes(self):
        middleware = APILoggerMiddleware(lambda request: None)
        for enabled, api, groups, expected in (
            (False, True, ("profiling",), False),
            (True, True, ("logger",), True),
            (True, False, ("profiling",), True),
            (True, False, ("logger",), False),
            (False, True, ("profiling",), False),
        ):
            with (
                self.subTest(enabled=enabled, api=api, groups=groups),
                override_settings(
                    DRF_API_LOGGER_METRICS_ENABLED=enabled,
                    DRF_API_LOGGER_API_METRICS_ENABLED=api,
                    DRF_API_LOGGER_SECURITY_METRICS_ENABLED=False,
                    DRF_API_LOGGER_METRICS_GROUPS=groups,
                ),
            ):
                self.assertEqual(middleware._api_logger_enabled(), expected)

    def test_storage_enabled_retains_shortcut_without_metrics_lookup(self):
        middleware = APILoggerMiddleware(lambda request: None)
        middleware.DRF_API_LOGGER_SIGNAL = True
        with patch.object(
            metrics_settings,
            "metrics_enabled",
            side_effect=AssertionError("unnecessary master lookup"),
        ):
            self.assertTrue(middleware._api_logger_enabled())
