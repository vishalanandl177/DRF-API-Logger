"""Individual enum/collection members, defaults, live reads and safe fallbacks."""

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from drf_api_logger.metrics import prometheus
from drf_api_logger.metrics.labels import build_http_labels
from drf_api_logger.metrics.settings import ALLOWED_LABELS, DEFAULT_METRIC_LABELS
from tests.contract_fixtures import NativeFixture


class EnumCertification(SimpleTestCase):
    databases = frozenset({"default"})

    def fixture(self, protocol, **options):
        prometheus.reset_prometheus_recorder_for_tests()
        self.addCleanup(prometheus.reset_prometheus_recorder_for_tests)
        return NativeFixture(
            self,
            protocol,
            {
                "DRF_API_LOGGER_METRICS_ENABLED": True,
                "DRF_API_LOGGER_API_METRICS_ENABLED": True,
                "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
                **options,
            },
        )

    def counters(self, *names):
        totals = dict.fromkeys(names, 0)
        recorder = prometheus._RECORDER
        if recorder:
            for family in recorder.registry.collect():
                for sample in family.samples:
                    if sample.name in totals:
                        totals[sample.name] += sample.value
        return totals

    def label(self, protocol, key):
        flag = "DRF_API_LOGGER_METRICS_LABELS"
        f = self.fixture(protocol)
        event = f.request()[0][0]
        # Exercise the exported label-projection API with an actual native event.
        with override_settings(**{flag: None}):
            delattr(settings, flag)
            default = build_http_labels(event)
        with override_settings(**{flag: DEFAULT_METRIC_LABELS}):
            self.assertEqual(build_http_labels(event), default)
        self.assertEqual(key in default, key in DEFAULT_METRIC_LABELS)
        with override_settings(**{flag: [key, key]}):
            f.request()
            value = (
                "POST"
                if key == "method"
                else "201"
                if key == "status_code"
                else "2xx"
                if key == "status_class"
                else "safe"
            )
            result = build_http_labels(
                {**event, key: value, "low_cardinality": {key: value}}
            )
            self.assertEqual(result, {key: value})
            self.assertEqual(
                build_http_labels({key: "private\nvalue"}), {key: "unknown"}
            )
        with override_settings(**{flag: []}):
            f.request()
            self.assertEqual(build_http_labels(event), {})
        with override_settings(**{flag: ["request_id", "invalid"]}):
            self.assertEqual(build_http_labels(event), {})

    def exporter(self, protocol, key):
        flag = "DRF_API_LOGGER_METRICS_EXPORTER"
        requests = "drf_api_logger_http_requests_total"
        f = self.fixture(protocol, **{flag: key})
        first = f.request()[0]
        self.assertEqual(len(first), 1)
        self.assertEqual(prometheus._RECORDER is not None, key == "prometheus")
        with override_settings(
            **{flag: "none" if key == "prometheus" else "prometheus"}
        ):
            f.request()
            self.assertEqual(self.counters(requests)[requests], 1)
        for value in (None, "prometheus", "invalid", ""):
            prometheus.reset_prometheus_recorder_for_tests()
            with override_settings(**{flag: value}):
                if value is None:
                    delattr(settings, flag)
                f.request()
                self.assertEqual(self.counters(requests)[requests], 1)

    def group(self, protocol, key):
        flag = "DRF_API_LOGGER_METRICS_GROUPS"
        f = self.fixture(protocol)

        def sample(value, omit=False):
            prometheus.reset_prometheus_recorder_for_tests()
            with override_settings(**{flag: value}):
                if omit:
                    delattr(settings, flag)
                f.request()
                recorder = prometheus._RECORDER
                recorder.increment_enqueued_logs()
                recorder.observe_profiling({}, {"view_and_serialization": 0.01})
                # The database worker may flush unrelated events into this registry.
                # Compare only metrics emitted by the request and the two calls above.
                return self.counters(
                    "drf_api_logger_request_overhead_seconds_count",
                    "drf_api_logger_log_events_enqueued_total",
                    "drf_api_logger_view_duration_seconds_count",
                    "drf_api_logger_http_requests_total",
                    "drf_api_logger_security_detection_duration_seconds_count",
                )

        default = sample(None, omit=True)
        self.assertEqual(default, sample(["logger", "pipeline"]))
        selected = sample([key])
        self.assertEqual(
            selected.get("drf_api_logger_request_overhead_seconds_count", 0),
            int(key == "logger"),
        )
        self.assertEqual(
            selected.get("drf_api_logger_log_events_enqueued_total", 0),
            int(key == "pipeline"),
        )
        self.assertEqual(
            selected.get("drf_api_logger_view_duration_seconds_count", 0),
            int(key == "profiling"),
        )
        # API/security use separate master flags, not membership in this list.
        self.assertEqual(selected["drf_api_logger_http_requests_total"], 1)
        self.assertEqual(
            selected["drf_api_logger_security_detection_duration_seconds_count"], 1
        )
        self.assertEqual(sample([key, key]), selected)
        self.assertEqual(sample(["invalid"]), default)
        self.assertEqual(sample([]), default)

    def path(self, protocol, key):
        flag = "DRF_API_LOGGER_PATH_TYPE"
        f = self.fixture(protocol, **{flag: key})
        path = "/nested/echo/?x=1"
        expected = path if key == "FULL_PATH" else "http://testserver" + path
        self.assertEqual(f.request(path)[0][0]["api"], expected)
        # Path mode is cached by middleware construction.
        with override_settings(
            **{flag: "FULL_PATH" if key != "FULL_PATH" else "ABSOLUTE"}
        ):
            self.assertEqual(f.request(path)[0][0]["api"], expected)
        f.stack.close()
        for value in (None, "ABSOLUTE", "invalid", ""):
            other = self.fixture(protocol, **{flag: value})
            if value is None:
                delattr(settings, flag)
            self.assertEqual(
                other.request(path)[0][0]["api"], "http://testserver" + path
            )
            other.stack.close()


def add_case(protocol, parent, key, method):
    def test(self):
        getattr(self, method)(protocol, key)

    test.__name__ = f"test_{protocol}__{method}__{key}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": parent + "." + key,
        "aspect": "behavior",
        "additional_aspects": [
            "default",
            "invalid_boundary",
            "lifetime",
            "application_invariants",
        ],
    }
    setattr(EnumCertification, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _parent, _keys, _method in (
        ("DRF_API_LOGGER_METRICS_LABELS", sorted(ALLOWED_LABELS), "label"),
        (
            "DRF_API_LOGGER_METRICS_GROUPS",
            ("api", "logger", "pipeline", "profiling", "security"),
            "group",
        ),
        ("DRF_API_LOGGER_METRICS_EXPORTER", ("none", "prometheus"), "exporter"),
        ("DRF_API_LOGGER_PATH_TYPE", ("ABSOLUTE", "RAW_URI", "FULL_PATH", "ROUTE_TEMPLATE"), "path"),
    ):
        for _key in _keys:
            add_case(_protocol, _parent, _key, _method)
