"""Exporter and inspection failures cannot replace responses or application errors."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.http import JsonResponse, StreamingHttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from drf_api_logger.middleware.api_logger_middleware import APILoggerMiddleware
from tests.contract_fixtures import NativeFixture


class MetricFailureIsolation(SimpleTestCase):
    databases = frozenset({"default"})

    @override_settings(
        DRF_API_LOGGER_METRICS_ENABLED=False,
        DRF_API_LOGGER_API_METRICS_ENABLED=False,
        DRF_API_LOGGER_SECURITY_METRICS_ENABLED=False,
    )
    def test_disabled_inspection_and_exception_metrics_do_no_work(self):
        middleware = APILoggerMiddleware(lambda request: JsonResponse({"ok": True}))
        response = Mock()
        with patch(
            "drf_api_logger.middleware.api_logger_middleware.get_recorder",
            side_effect=AssertionError("recorder queried"),
        ):
            self.assertIsNone(middleware._get_response_body_sample(response))
            middleware._record_exception_metrics(
                RuntimeError("application failure"), {}
            )
        self.assertIsNone(
            middleware._response_body_size_bytes(StreamingHttpResponse(iter([b"x"])))
        )
        self.assertIsNone(
            middleware._build_profiling_payload({"profile_this_request": False}, 0)
        )

    def test_profiling_fallback_is_cached_and_recorded_once(self):
        middleware = APILoggerMiddleware(lambda request: JsonResponse({"ok": True}))
        state = {
            "profile_this_request": True,
            "sql_data": {"query_count": 2},
            "middleware_before_start": 1,
            "middleware_before_end": 2,
            "view_start": 2,
            "view_end": 3,
        }
        data = {}
        recorder = Mock()
        with patch(
            "drf_api_logger.middleware.api_logger_middleware.get_recorder",
            return_value=recorder,
        ):
            middleware._add_profiling_data(data, state, 3)
            middleware._add_profiling_data({}, state, 3)
        self.assertEqual(data["sql_query_count"], 2)
        self.assertEqual(data["profiling_data"]["view_and_serialization"], 1)
        self.assertIs(data["profiling_data"], state["profiling_payload"])
        recorder.observe_profiling.assert_called_once()

    def test_each_export_failure_preserves_real_http_response(self):
        for protocol in ("wsgi", "asgi"):
            for method in (
                "increment_active_requests",
                "decrement_active_requests",
                "observe_http_request",
                "observe_payload_capture",
                "observe_masking",
                "observe_serialization",
                "observe_profiling",
                "observe_logger_overhead",
                "observe_security_detection",
                "observe_security_event",
                "increment_security_detection_error",
                "increment_skipped_logs",
            ):
                with self.subTest(protocol=protocol, method=method):
                    recorder = Mock()
                    getattr(recorder, method).side_effect = RuntimeError(
                        "private exporter detail"
                    )
                    options = {
                        "DRF_API_LOGGER_DATABASE": True,
                        "DRF_API_LOGGER_METRICS_ENABLED": True,
                        "DRF_API_LOGGER_API_METRICS_ENABLED": True,
                        "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
                        "DRF_API_LOGGER_ENABLE_PROFILING": True,
                    }
                    if method == "increment_skipped_logs":
                        options["DRF_API_LOGGER_POLICY"] = {"default": {"log": False}}
                    f = NativeFixture(self, protocol, options)
                    with patch(
                        "drf_api_logger.middleware.api_logger_middleware.get_recorder",
                        return_value=recorder,
                    ):

                        def evaluate(context, error_callback):
                            error_callback("synthetic", ValueError("private"))
                            return [object()]

                        with patch(
                            "drf_api_logger.middleware.api_logger_middleware.evaluate_security_signals",
                            side_effect=evaluate,
                        ):
                            events, _ = f.request()
                    self.assertTrue(getattr(recorder, method).called)
                    self.assertNotIn("private", str(events))
                    f.stack.close()

    @override_settings(
        DRF_API_LOGGER_SIGNAL=True,
        DRF_API_LOGGER_DATABASE=False,
        DRF_API_LOGGER_METRICS_ENABLED=True,
        DRF_API_LOGGER_API_METRICS_ENABLED=True,
        DRF_API_LOGGER_SECURITY_METRICS_ENABLED=True,
    )
    def test_sync_async_application_exception_identity_survives_broken_metrics(self):
        for asynchronous in (False, True):
            error = RuntimeError("application error")

            def fail(request, error=error):
                raise error

            async def afail(request, error=error):
                raise error

            middleware = APILoggerMiddleware(afail if asynchronous else fail)
            request = RequestFactory().get("/echo/")
            recorder = Mock()
            recorder.increment_http_exception.side_effect = RuntimeError("exporter")
            recorder.increment_security_detection_error.side_effect = RuntimeError(
                "exporter"
            )
            recorder.observe_security_detection.side_effect = RuntimeError("exporter")
            with (
                patch(
                    "drf_api_logger.middleware.api_logger_middleware.get_recorder",
                    return_value=recorder,
                ),
                patch(
                    "drf_api_logger.middleware.api_logger_middleware.evaluate_security_signals",
                    side_effect=ValueError("rule"),
                ),
                self.assertRaises(RuntimeError) as caught,
            ):
                if asynchronous:
                    asyncio.run(middleware(request))
                else:
                    middleware(request)
            self.assertIs(caught.exception, error)
            self.assertTrue(recorder.increment_http_exception.called)

    def test_unreadable_payloads_and_size_headers_do_not_raise(self):
        middleware = APILoggerMiddleware(lambda request: JsonResponse({"ok": True}))

        class Broken:
            streaming = False

            @property
            def body(self):
                raise OSError("unreadable request")

            @property
            def content(self):
                raise OSError("unreadable response")

            def get(self, key):
                raise ValueError("unreadable header")

        with override_settings(
            DRF_API_LOGGER_METRICS_ENABLED=True,
            DRF_API_LOGGER_SECURITY_METRICS_ENABLED=True,
            DRF_API_LOGGER_SECURITY_BODY_INSPECTION={"inspect_response_body": True},
        ):
            self.assertIsNone(middleware._get_request_body_sample(Broken()))
            self.assertIsNone(middleware._get_response_body_sample(Broken()))
            self.assertIsNone(
                middleware._get_response_body_sample(
                    StreamingHttpResponse(iter([b"x"]))
                )
            )
            with override_settings(
                DRF_API_LOGGER_SECURITY_BODY_INSPECTION={
                    "max_body_bytes": 0,
                    "inspect_response_body": True,
                }
            ):
                self.assertEqual(middleware._get_response_body_sample(Broken()), b"")
        self.assertIsNone(middleware._response_body_size_bytes(Broken()))
        for value, expected in (
            (None, 0),
            ("", 0),
            ("10", 10),
            ("-1", None),
            ("invalid", None),
        ):
            self.assertEqual(
                middleware._request_body_size_bytes(
                    SimpleNamespace(META={"CONTENT_LENGTH": value})
                ),
                expected,
            )
        for value, expected in (("10", 10), ("-1", None), ("", 2), (None, 2)):
            response = Mock(streaming=False, content=b"xx")
            response.get.return_value = value
            self.assertEqual(middleware._response_body_size_bytes(response), expected)

    def test_failed_business_callback_and_stale_labels_are_contained(self):
        middleware = APILoggerMiddleware(lambda request: JsonResponse({"ok": True}))
        with override_settings(
            DRF_API_LOGGER_SECURITY_CONTEXT_GETTER=Mock(
                side_effect=RuntimeError("private callback detail")
            )
        ):
            self.assertEqual(
                middleware._business_context(RequestFactory().get("/")), {}
            )
        state = {
            "low_cardinality": {
                "route": "unknown",
                "view_name": "unknown",
                "status_class": "",
            },
            "resolver_match": None,
        }
        self.assertEqual(
            middleware._metrics_low_cardinality(state, status_code=500)["status_class"],
            "5xx",
        )
        self.assertEqual(
            middleware._metrics_low_cardinality(state, status_code=500)["route"],
            "unresolved",
        )
        recorder = Mock()
        with patch(
            "drf_api_logger.middleware.api_logger_middleware.get_recorder",
            return_value=recorder,
        ):
            middleware._record_profiling_metrics(
                {"profiling_metrics_recorded": True}, {"sql": {}}
            )
        recorder.observe_profiling.assert_not_called()
