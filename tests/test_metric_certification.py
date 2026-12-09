"""Real request/exporter checks for native metric defaults and read lifetimes."""

from contextlib import contextmanager
from unittest.mock import Mock, patch

from asgiref.sync import async_to_sync
from django.conf import settings
from django.test import AsyncClient, Client, SimpleTestCase, override_settings

from drf_api_logger.metrics import prometheus, rules
from drf_api_logger.metrics.labels import build_http_labels
from drf_api_logger.metrics.recorder import NOOP_RECORDER
from drf_api_logger.metrics.security import evaluate_security_signals
from tests.test_flag_contracts import BASE
from tests.test_flag_services import METRIC_FLAGS

DEFAULTS = {
    "METRICS_ENABLED": False,
    "API_METRICS_ENABLED": False,
    "METRICS_EXPORTER": "prometheus",
    "METRICS_GROUPS": ("logger", "pipeline"),
    "METRICS_LABELS": ("method", "route", "view_name", "status_class"),
    "METRICS_MAX_LABEL_LENGTH": 128,
    "METRICS_PROMETHEUS_NAMESPACE": "drf_api_logger",
    "METRICS_HISTOGRAM_BUCKETS_SECONDS": (
        0.001,
        0.0025,
        0.005,
        0.01,
        0.025,
        0.05,
        0.1,
        0.25,
        0.5,
        1,
        2.5,
        5,
        10,
    ),
    "METRICS_SIZE_BUCKETS_BYTES": (
        100,
        500,
        1000,
        5000,
        10000,
        50000,
        100000,
        500000,
        1000000,
        5000000,
    ),
    "SLOW_API_ABOVE": None,
    "SECURITY_METRICS_ENABLED": False,
    "SECURITY_BODY_INSPECTION": {
        "enabled": True,
        "max_body_bytes": 8192,
        "inspect_request_body": True,
        "inspect_response_body": False,
    },
    "SECURITY_RULES": {},
    "SECURITY_ACTOR_TRACKING": {
        "enabled": True,
        "strategy": "hmac_fingerprint",
        "include_ip": True,
        "include_user_id": True,
        "include_user_agent_family": True,
    },
    "SECURITY_CONTEXT_GETTER": None,
}


def actor_first(request, **kwargs):
    return {"actor_type": "first"}


def actor_second(request, **kwargs):
    return {"actor_type": "second"}


class MetricCertification(SimpleTestCase):
    databases = frozenset({"default"})

    def setUp(self):
        super().setUp()
        # The application startup worker may still deliver earlier tests' logs.
        # Isolate its exporter before resetting the request-only registry. Worker
        # metrics have separate tests; request recording remains fully real here.
        worker_metrics = patch(
            "drf_api_logger.insert_log_into_database.get_recorder",
            return_value=NOOP_RECORDER,
        )
        worker_metrics.start()
        self.addCleanup(worker_metrics.stop)

    def test_background_delivery_does_not_contaminate_request_snapshot(self):
        from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase

        with self.session("wsgi", {}) as (post, _):
            self.request(post)
            with (
                patch("drf_api_logger.insert_log_into_database.signal.signal"),
                patch("drf_api_logger.insert_log_into_database.close_old_connections"),
                patch("drf_api_logger.insert_log_into_database.APILogsModel") as model,
            ):
                worker = InsertLogIntoDatabase()
                worker._insert_into_data_base([Mock()])
                model.objects.using.return_value.bulk_create.assert_called_once()
            samples = self.request(post)
            self.assertEqual(self.total(samples, "http_requests_total"), 2)
            self.assertEqual(self.total(samples, "log_events_processed_total"), 0)

    @contextmanager
    def session(self, protocol, options, omit=None):
        prometheus.reset_prometheus_recorder_for_tests()
        rules.reset_security_rule_state_for_tests()
        contexts = []

        def observe(context, **kwargs):
            contexts.append(context)
            return evaluate_security_signals(context, **kwargs)

        base = {
            **BASE,
            "DRF_API_LOGGER_METRICS_ENABLED": True,
            "DRF_API_LOGGER_API_METRICS_ENABLED": True,
            "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
            **options,
        }
        try:
            with (
                override_settings(**base),
                patch("drf_api_logger.apps.LOGGER_THREAD", Mock()),
                patch(
                    "drf_api_logger.middleware.api_logger_middleware.evaluate_security_signals",
                    side_effect=observe,
                ),
            ):
                if omit and hasattr(settings, omit):
                    delattr(settings, omit)
                client = Client() if protocol == "wsgi" else AsyncClient()
                yield (
                    (client.post if protocol == "wsgi" else async_to_sync(client.post)),
                    contexts,
                )
        finally:
            prometheus.reset_prometheus_recorder_for_tests()
            rules.reset_security_rule_state_for_tests()

    def request(self, post):
        body = b'{"text":"<script>fixture</script>"}'
        response = post("/echo/", data=body, content_type="application/json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.content, body)
        recorder = prometheus._RECORDER
        return (
            [
                sample
                for family in recorder.registry.collect()
                for sample in family.samples
            ]
            if recorder
            else []
        )

    def total(self, samples, suffix):
        return sum(sample.value for sample in samples if sample.name.endswith(suffix))

    def snapshot(self, protocol, flag, value, omit=False):
        with self.session(protocol, {flag: value}, flag if omit else None) as (
            post,
            contexts,
        ):
            samples = self.request(post)
            result = [
                (
                    s.name,
                    sorted(s.labels.items()),
                    s.value if not s.name.endswith("_bucket") else None,
                )
                for s in samples
                if s.name.endswith(("_total", "_count", "_bucket"))
            ]
            context = contexts[-1] if contexts else None
            return (
                result,
                None
                if context is None
                else (
                    context.request_body_sample,
                    context.response_body_sample,
                    context.actor_fingerprint is not None,
                    context.business_context,
                ),
                build_http_labels(
                    {"method": "POST", "route": "echo/", "status_code": 201}
                ),
            )

    def defaults(self, protocol, suffix):
        flag = "DRF_API_LOGGER_" + suffix
        self.assertEqual(
            self.snapshot(protocol, flag, DEFAULTS[suffix], omit=True),
            self.snapshot(protocol, flag, DEFAULTS[suffix]),
        )

    def invalid(self, protocol, suffix):
        flag = "DRF_API_LOGGER_" + suffix
        if suffix in (
            "METRICS_ENABLED",
            "API_METRICS_ENABLED",
            "SECURITY_METRICS_ENABLED",
        ):
            from drf_api_logger.configuration import check_configuration

            with override_settings(**{flag: "False"}):
                self.assertTrue(
                    any(flag in message.msg for message in check_configuration(None))
                )
            self.assertEqual(
                self.snapshot(protocol, flag, "False"),
                self.snapshot(protocol, flag, True),
            )
            return
        bad = {
            "METRICS_EXPORTER": "invalid",
            "METRICS_GROUPS": ["invalid"],
            "METRICS_LABELS": "invalid",
            "METRICS_MAX_LABEL_LENGTH": -1,
            "METRICS_PROMETHEUS_NAMESPACE": "",
            "METRICS_HISTOGRAM_BUCKETS_SECONDS": [2, 1],
            "METRICS_SIZE_BUCKETS_BYTES": [float("inf")],
            "SLOW_API_ABOVE": -1,
            "SECURITY_BODY_INSPECTION": [],
            "SECURITY_RULES": [],
            "SECURITY_ACTOR_TRACKING": [],
            "SECURITY_CONTEXT_GETTER": "missing.callback",
        }[suffix]
        self.assertEqual(
            self.snapshot(protocol, flag, bad),
            self.snapshot(protocol, flag, DEFAULTS[suffix]),
        )

    def lifetime(self, protocol, suffix):
        flag = "DRF_API_LOGGER_" + suffix
        pairs = {
            "METRICS_ENABLED": (True, False),
            "API_METRICS_ENABLED": (True, False),
            "METRICS_EXPORTER": ("prometheus", "none"),
            "METRICS_GROUPS": (["logger"], ["pipeline"]),
            "METRICS_LABELS": (["method"], ["route"]),
            "METRICS_MAX_LABEL_LENGTH": (128, 1),
            "METRICS_PROMETHEUS_NAMESPACE": ("first_namespace", "second_namespace"),
            "METRICS_HISTOGRAM_BUCKETS_SECONDS": ([0.1, 1], [0.2, 2]),
            "METRICS_SIZE_BUCKETS_BYTES": ([1, 100], [2, 200]),
            "SLOW_API_ABOVE": (0, 1000000),
            "SECURITY_METRICS_ENABLED": (True, False),
            "SECURITY_BODY_INSPECTION": ({"enabled": True}, {"enabled": False}),
            "SECURITY_RULES": (
                {"payload_attack_patterns": True},
                {"payload_attack_patterns": False},
            ),
            "SECURITY_ACTOR_TRACKING": ({"enabled": True}, {"enabled": False}),
            "SECURITY_CONTEXT_GETTER": (actor_first, actor_second),
        }
        initial, updated = pairs[suffix]
        with self.session(protocol, {flag: initial}) as (post, contexts):
            first = self.request(post)
            original = prometheus._RECORDER
            labels_before = build_http_labels({"method": "POST", "route": "echo/"})
            with override_settings(**{flag: updated}):
                second = self.request(post)
                labels_after = build_http_labels({"method": "POST", "route": "echo/"})
            if suffix in ("METRICS_ENABLED", "API_METRICS_ENABLED", "METRICS_EXPORTER"):
                self.assertEqual(self.total(first, "http_requests_total"), 1)
                self.assertEqual(self.total(second, "http_requests_total"), 1)
            elif suffix == "METRICS_GROUPS":
                self.assertEqual(
                    self.total(second, "request_overhead_seconds_count"), 1
                )
            elif suffix == "METRICS_LABELS":
                self.assertEqual(labels_before, {"method": "POST"})
                self.assertEqual(labels_after, {"route": "echo/"})
            elif suffix == "METRICS_MAX_LABEL_LENGTH":
                self.assertEqual(
                    {
                        s.labels["route"]
                        for s in second
                        if s.name.endswith("http_requests_total")
                    },
                    {"echo/", "unknown"},
                )
            elif suffix == "METRICS_PROMETHEUS_NAMESPACE":
                self.assertIs(prometheus._RECORDER, original)
                self.assertTrue(
                    all(s.name.startswith("first_namespace_") for s in second)
                )
                self.assertEqual(self.total(second, "http_requests_total"), 2)
            elif suffix in (
                "METRICS_HISTOGRAM_BUCKETS_SECONDS",
                "METRICS_SIZE_BUCKETS_BYTES",
            ):
                name = (
                    "http_request_duration_seconds_bucket"
                    if suffix.endswith("SECONDS")
                    else "http_request_body_size_bytes_bucket"
                )
                self.assertEqual(
                    {float(s.labels["le"]) for s in second if s.name.endswith(name)},
                    set(initial) | {float("inf")},
                )
            elif suffix == "SLOW_API_ABOVE":
                self.assertEqual(self.total(second, "http_slow_requests_total"), 1)
            elif suffix == "SECURITY_METRICS_ENABLED":
                self.assertEqual(len(contexts), 1)
            elif suffix == "SECURITY_BODY_INSPECTION":
                self.assertTrue(contexts[0].request_body_sample)
                self.assertIsNone(contexts[1].request_body_sample)
            elif suffix == "SECURITY_RULES":
                self.assertGreater(self.total(first, "security_rule_matches_total"), 0)
                self.assertEqual(
                    self.total(first, "security_rule_matches_total"),
                    self.total(second, "security_rule_matches_total"),
                )
            elif suffix == "SECURITY_ACTOR_TRACKING":
                self.assertIsNotNone(contexts[0].actor_fingerprint)
                self.assertIsNone(contexts[1].actor_fingerprint)
            else:
                self.assertEqual(
                    [c.business_context for c in contexts],
                    [{"actor_type": "first"}, {"actor_type": "second"}],
                )


def add_case(protocol, suffix, aspect):
    def test(self):
        getattr(
            self,
            {"default": "defaults", "invalid_boundary": "invalid"}.get(aspect, aspect),
        )(protocol, suffix)

    test.__name__ = f"test_{protocol}__{suffix}__{aspect}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": "DRF_API_LOGGER_" + suffix,
        "aspect": aspect,
        "additional_aspects": ["application_invariants"],
    }
    setattr(MetricCertification, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _suffix in METRIC_FLAGS:
        for _aspect in ("default", "invalid_boundary", "lifetime"):
            add_case(_protocol, _suffix, _aspect)
