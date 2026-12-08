"""Observable native metrics, security, storage and admin configuration effects."""

import importlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.admin import AdminSite
from django.test import RequestFactory, SimpleTestCase, override_settings

from drf_api_logger.configuration import check_configuration
from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase
from drf_api_logger.metrics import prometheus, rules
from drf_api_logger.metrics.labels import build_http_labels
from tests import test_flag_contracts as native_contracts


def business_context(request, **kwargs):
    return {
        "is_sensitive_route": True,
        "actor_type": "service",
        "private": "never-emit",
    }


def transform(data):
    return {**data, "api": "/transformed/"}


def drop(data):
    return None


class MetricsContracts(SimpleTestCase):
    databases = frozenset({"default"})
    request = native_contracts.NativeAdapterContracts.request

    def setUp(self):
        prometheus.reset_prometheus_recorder_for_tests()
        self.addCleanup(prometheus.reset_prometheus_recorder_for_tests)

    def samples(self, protocol, options=None, body=b'{"ok":1}'):
        prometheus.reset_prometheus_recorder_for_tests()
        config = {
            "DRF_API_LOGGER_METRICS_ENABLED": True,
            "DRF_API_LOGGER_API_METRICS_ENABLED": True,
            **(options or {}),
        }
        events, _, _ = self.request(protocol, config, body=body)
        recorder = prometheus._RECORDER
        samples = (
            [
                sample
                for family in recorder.registry.collect()
                for sample in family.samples
            ]
            if recorder
            else []
        )
        return samples, events

    def total(self, samples, suffix):
        return sum(sample.value for sample in samples if sample.name.endswith(suffix))

    def exercise(self, protocol, flag):
        if flag in (
            "DRF_API_LOGGER_METRICS_ENABLED",
            "DRF_API_LOGGER_API_METRICS_ENABLED",
            "DRF_API_LOGGER_METRICS_EXPORTER",
        ):
            for value, expected in ((False, 0), (True, 1)):
                option = (
                    ("prometheus" if value else "none")
                    if flag.endswith("EXPORTER")
                    else value
                )
                samples, _ = self.samples(protocol, {flag: option})
                self.assertEqual(self.total(samples, "http_requests_total"), expected)
        elif flag == "DRF_API_LOGGER_METRICS_GROUPS":
            for groups in (["logger"], ["pipeline"], ["api"], [], ["invalid"]):
                samples, _ = self.samples(protocol, {flag: groups})
                self.assertEqual(self.total(samples, "http_requests_total"), 1)
                self.assertEqual(
                    self.total(samples, "request_overhead_seconds_count"),
                    int(groups in (["logger"], [], ["invalid"])),
                )
        elif flag == "DRF_API_LOGGER_METRICS_LABELS":
            with override_settings(**{flag: ["route"]}):
                labels = build_http_labels(
                    {"method": "POST", "low_cardinality": {"route": "echo/"}}
                )
                self.assertEqual(labels, {"route": "echo/"})
            samples, _ = self.samples(protocol, {flag: ["route"]})
            emitted = next(s for s in samples if s.name.endswith("http_requests_total"))
            self.assertEqual(
                set(emitted.labels), {"method", "route", "view_name", "status_class"}
            )
        elif flag == "DRF_API_LOGGER_METRICS_MAX_LABEL_LENGTH":
            samples, _ = self.samples(protocol, {flag: 1})
            emitted = next(s for s in samples if s.name.endswith("http_requests_total"))
            self.assertEqual(emitted.labels["route"], "unknown")
        elif flag == "DRF_API_LOGGER_METRICS_PROMETHEUS_NAMESPACE":
            samples, _ = self.samples(protocol, {flag: "contract_metrics"})
            self.assertTrue(samples)
            self.assertTrue(
                all(s.name.startswith("contract_metrics_") for s in samples)
            )
        elif flag in (
            "DRF_API_LOGGER_METRICS_HISTOGRAM_BUCKETS_SECONDS",
            "DRF_API_LOGGER_METRICS_SIZE_BUCKETS_BYTES",
        ):
            buckets = [0.001, 0.1, 1] if flag.endswith("SECONDS") else [1, 8, 100]
            samples, _ = self.samples(protocol, {flag: buckets})
            suffix = (
                "http_request_duration_seconds_bucket"
                if flag.endswith("SECONDS")
                else "http_request_body_size_bytes_bucket"
            )
            matching = [s for s in samples if s.name.endswith(suffix)]
            self.assertEqual(
                {float(s.labels["le"]) for s in matching}, set(buckets) | {float("inf")}
            )
            self.assertEqual(
                next(s.value for s in matching if s.labels["le"] == "+Inf"), 1
            )
        elif flag == "DRF_API_LOGGER_SLOW_API_ABOVE":
            for value, expected in ((0, 1), (1000000, 0)):
                samples, _ = self.samples(protocol, {flag: value})
                self.assertEqual(
                    self.total(samples, "http_slow_requests_total"), expected
                )
        elif flag in (
            "DRF_API_LOGGER_SECURITY_METRICS_ENABLED",
            "DRF_API_LOGGER_SECURITY_BODY_INSPECTION",
            "DRF_API_LOGGER_SECURITY_RULES",
        ):
            for enabled in (False, True):
                value = (
                    {"enabled": enabled}
                    if flag.endswith("BODY_INSPECTION")
                    else {"payload_attack_patterns": enabled}
                    if flag.endswith("RULES")
                    else enabled
                )
                options = {"DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True, flag: value}
                samples, _ = self.samples(
                    protocol, options, body=b'{"text":"<script>fixture</script>"}'
                )
                self.assertEqual(
                    self.total(samples, "security_rule_matches_total") > 0, enabled
                )
        elif flag == "DRF_API_LOGGER_SECURITY_ACTOR_TRACKING":
            seen = []
            from drf_api_logger.metrics.security import evaluate_security_signals

            def observe(context, **kwargs):
                seen.append(context.actor_fingerprint)
                return evaluate_security_signals(context, **kwargs)

            for value in (False, True):
                with patch(
                    "drf_api_logger.middleware.api_logger_middleware.evaluate_security_signals",
                    side_effect=observe,
                ):
                    self.samples(
                        protocol,
                        {
                            "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
                            flag: {"enabled": value},
                        },
                    )
                self.assertEqual(seen[-1] is not None, value)
        elif flag == "DRF_API_LOGGER_SECURITY_CONTEXT_GETTER":
            samples, events = self.samples(
                protocol,
                {
                    "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
                    "DRF_API_LOGGER_SECURITY_RULES": {"business_logic_hooks": True},
                    flag: "tests.test_flag_services.business_context",
                },
            )
            self.assertGreater(self.total(samples, "security_rule_matches_total"), 0)
            self.assertNotIn("never-emit", str(samples) + str(events))
        else:
            raise AssertionError(flag)


METRIC_FLAGS = (
    "METRICS_ENABLED",
    "API_METRICS_ENABLED",
    "METRICS_EXPORTER",
    "METRICS_GROUPS",
    "METRICS_LABELS",
    "METRICS_MAX_LABEL_LENGTH",
    "METRICS_PROMETHEUS_NAMESPACE",
    "METRICS_HISTOGRAM_BUCKETS_SECONDS",
    "METRICS_SIZE_BUCKETS_BYTES",
    "SLOW_API_ABOVE",
    "SECURITY_METRICS_ENABLED",
    "SECURITY_BODY_INSPECTION",
    "SECURITY_RULES",
    "SECURITY_ACTOR_TRACKING",
    "SECURITY_CONTEXT_GETTER",
)


def add_metric(protocol, suffix):
    flag = "DRF_API_LOGGER_" + suffix

    def test(self):
        self.exercise(protocol, flag)

    test.__name__ = f"test_{protocol}__{flag}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": flag,
        "aspect": "adapter_behavior",
    }
    setattr(MetricsContracts, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _suffix in METRIC_FLAGS:
        add_metric(_protocol, _suffix)


class NativeServiceContracts(SimpleTestCase):
    def worker(self, **options):
        with (
            override_settings(**options),
            patch("drf_api_logger.insert_log_into_database.signal.signal"),
        ):
            return InsertLogIntoDatabase()

    def test_DRF_LOGGER_INTERVAL(self):
        worker = self.worker(DRF_LOGGER_INTERVAL=7)

        def wait(seconds):
            self.assertEqual(seconds, 7)
            worker._stop_event.set()

        with patch.object(worker._flush_event, "wait", side_effect=wait) as waiter:
            worker.start_queue_process()
        waiter.assert_called_once_with(7)

    def test_DRF_LOGGER_QUEUE_MAX_SIZE(self):
        worker = self.worker(DRF_LOGGER_QUEUE_MAX_SIZE=2)
        worker.put_log_data({"api": "/one"})
        self.assertFalse(worker._flush_event.is_set())
        worker.put_log_data({"api": "/two"})
        self.assertTrue(worker._flush_event.is_set())
        for _ in range(3):
            worker.put_log_data({"api": "/later"})
        sizes = []
        with patch.object(
            worker,
            "_insert_into_data_base",
            side_effect=lambda batch: sizes.append(len(batch)),
        ):
            worker._start_bulk_insertion()
        self.assertEqual(sizes, [2, 2, 1])

    def test_DRF_LOGGER_QUEUE_MAX_BYTES(self):
        for cap in (None, 2048):
            worker = self.worker(DRF_LOGGER_QUEUE_MAX_BYTES=cap)
            for _ in range(20):
                worker.put_log_data({"api": "/" + "x" * 200})
            status = worker.get_status()
            self.assertEqual(status["dropped_count"] > 0, cap is not None)
            if cap:
                self.assertLessEqual(status["queue_bytes"], cap)
            with patch.object(worker, "_insert_into_data_base"):
                worker._start_bulk_insertion()
            self.assertEqual(worker.get_status()["queue_bytes"], 0)

    def test_DRF_API_LOGGER_CUSTOM_HANDLER(self):
        for callback in ("transform", "drop"):
            worker = self.worker(
                DRF_API_LOGGER_CUSTOM_HANDLER="tests.test_flag_services." + callback
            )
            worker.put_log_data({"api": "/original/"})
            if callback == "drop":
                self.assertEqual(worker.get_status()["dropped_count"], 1)
                self.assertTrue(worker._queue.empty())
            else:
                self.assertEqual(worker._queue.get_nowait().api, "/transformed/")

    def test_DRF_API_LOGGER_DEFAULT_DATABASE(self):
        worker = self.worker(DRF_API_LOGGER_DEFAULT_DATABASE="contract_logs")
        worker.put_log_data({"api": "/one"})
        with (
            patch(
                "drf_api_logger.insert_log_into_database.APILogsModel.objects"
            ) as manager,
            patch("drf_api_logger.insert_log_into_database.close_old_connections"),
        ):
            worker._start_bulk_insertion()
        manager.using.assert_called_once_with("contract_logs")
        manager.using.return_value.bulk_create.assert_called_once()

    def test_DRF_API_LOGGER_TIMEDELTA(self):
        from drf_api_logger.admin import APILogsAdmin
        from drf_api_logger.models import APILogsModel

        value = datetime(2026, 1, 1, tzinfo=timezone.utc)
        obj = SimpleNamespace(added_on=value)
        with override_settings(DRF_API_LOGGER_TIMEDELTA=90):
            admin = APILogsAdmin(APILogsModel, AdminSite())
        with override_settings(DRF_API_LOGGER_TIMEDELTA=0):
            self.assertEqual(
                admin.added_on_time(obj),
                (value + timedelta(minutes=90)).strftime("%d %b %Y %H:%M:%S"),
            )
        self.assertEqual(obj.added_on, value)

    def test_DRF_API_LOGGER_SECURITY_WINDOW_SECONDS(self):
        self.addCleanup(rules.reset_security_rule_state_for_tests)
        with override_settings(DRF_API_LOGGER_SECURITY_WINDOW_SECONDS=2):
            rules.reset_security_rule_state_for_tests()
            state = rules.AUTH_FAILURE_STATE
            state.increment("fixture", now=100)
        with override_settings(DRF_API_LOGGER_SECURITY_WINDOW_SECONDS=100):
            self.assertEqual(state.get("fixture", now=102), 1)
            self.assertEqual(state.get("fixture", now=102.01), 0)

    def test_DRF_API_LOGGER_SECURITY_MODE(self):
        with override_settings(DRF_API_LOGGER_SECURITY_MODE="block"):
            self.assertTrue(
                any("SECURITY_MODE" in error.msg for error in check_configuration(None))
            )
        with override_settings(DRF_API_LOGGER_SECURITY_MODE="detect"):
            self.assertFalse(
                any("SECURITY_MODE" in error.msg for error in check_configuration(None))
            )

    def test_DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_PATH(self):
        from drf_api_logger.metrics import urls

        self.addCleanup(importlib.reload, urls)
        with override_settings(
            DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_PATH="private/contract"
        ):
            importlib.reload(urls)
            self.assertIsNotNone(urls.urlpatterns[0].resolve("private/contract/"))
        self.assertIsNotNone(urls.urlpatterns[0].resolve("private/contract/"))

    def test_DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_ENABLED(self):
        from django.http import Http404

        from drf_api_logger.metrics.views import prometheus_metrics_view

        request = RequestFactory().get("/metrics/")
        with (
            override_settings(DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_ENABLED=False),
            self.assertRaises(Http404),
        ):
            prometheus_metrics_view(request)
        with (
            override_settings(DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_ENABLED=True),
            patch(
                "drf_api_logger.metrics.views.generate_prometheus_latest",
                return_value=b"fixture 1\n",
            ),
        ):
            response = prometheus_metrics_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"fixture 1\n")


for _name, _method in NativeServiceContracts.__dict__.copy().items():
    if _name.startswith("test_DRF_"):
        _method.contract = {
            "framework": "django",
            "protocol": "service",
            "flag": _name[5:],
            "aspect": "service_behavior",
        }
