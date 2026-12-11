"""All native configuration names participate in a deterministic covering array.

Levels are representative valid values, not every possible numeric/string value.
Single-valued detect mode is retained as a fixed factor. Request-admitting rows
supplement the array so filtering cannot hide the work of other enabled options.
"""

import json
from itertools import combinations, product
from pathlib import Path
from threading import get_ident
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase
from drf_api_logger.metrics import prometheus, rules
from drf_api_logger.models import APILogsModel
from tests.contract_fixtures import NativeFixture
from tests.test_flag_defaults import DEFAULTS as REQUEST_DEFAULTS
from tests.test_metric_certification import DEFAULTS as METRIC_DEFAULTS
from tests.test_service_certification import WORKER

ALTERNATIVES = {
    "DATABASE": True,
    "SIGNAL": True,
    "METHODS": ["GET"],
    "STATUS_CODES": [400],
    "SKIP_URL_NAME": ["echo"],
    "SKIP_NAMESPACE": ["contract"],
    "PATH_TYPE": "FULL_PATH",
    "EXCLUDE_KEYS": ["account"],
    "CONTENT_TYPES": ["application/json"],
    "MAX_REQUEST_BODY_SIZE": 1,
    "MAX_RESPONSE_BODY_SIZE": 1,
    "ENABLE_CORRELATION": True,
    "ENABLE_LOGGING_CONTEXT": True,
    "CORRELATION_REQUEST_ID_HEADERS": ["X-Other"],
    "CORRELATION_TRACE_ID_HEADERS": ["X-Trace-ID"],
    "CORRELATION_CONTEXT_FUNC": "tests.test_flag_contracts.context_callback",
    "ENABLE_TRACING": True,
    "TRACING_FUNC": "tests.test_flag_contracts.tracing_callback",
    "TRACING_ID_HEADER_NAME": "X-Trace-ID",
    "POLICY": {"default": {"response_body": False}},
    "POLICY_FUNC": "tests.test_flag_contracts.policy_callback",
    "ENABLE_PROFILING": True,
    "PROFILING_SAMPLE_RATE": 0.0,
    "PROFILING_SQL_TRACKING": False,
    "METRICS_ENABLED": True,
    "API_METRICS_ENABLED": True,
    "METRICS_EXPORTER": "none",
    "METRICS_GROUPS": ["api", "security", "profiling"],
    "METRICS_LABELS": ["route"],
    "METRICS_MAX_LABEL_LENGTH": 8,
    "METRICS_PROMETHEUS_NAMESPACE": "pair_metrics",
    "METRICS_HISTOGRAM_BUCKETS_SECONDS": [0.1, 1],
    "METRICS_SIZE_BUCKETS_BYTES": [1, 100],
    "SLOW_API_ABOVE": 0,
    "SECURITY_METRICS_ENABLED": True,
    "SECURITY_BODY_INSPECTION": {"enabled": False},
    "SECURITY_RULES": {"payload_attack_patterns": False},
    "SECURITY_ACTOR_TRACKING": {"enabled": False},
    "SECURITY_CONTEXT_GETTER": "tests.test_flag_services.business_context",
}
LEVELS = {
    "DRF_API_LOGGER_" + key: (default, ALTERNATIVES[key])
    for key, default in {**REQUEST_DEFAULTS, **METRIC_DEFAULTS}.items()
}
LEVELS.update(
    {name: (default, changed) for name, (default, changed, _) in WORKER.items()}
)
LEVELS.update(
    {
        "DRF_API_LOGGER_TIMEDELTA": (0, 60),
        "DRF_API_LOGGER_SECURITY_WINDOW_SECONDS": (300, 1),
        "DRF_API_LOGGER_SECURITY_MODE": ("detect", "detect"),
        "DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_ENABLED": (False, True),
        "DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_PATH": (
            "metrics/",
            "private/metrics/",
        ),
        "DRF_API_LOGGER_STRUCTURED_ONLY": (False, True),
        "DRF_API_LOGGER_TRUSTED_PROXIES": ([], ["127.0.0.1"]),
    }
)
CASES = [
    {name: (row & (column + 1)).bit_count() % 2 for column, name in enumerate(LEVELS)}
    for row in range(64)
]
# No pair is prohibited: native context/profiling prerequisites can be unmet.
# These rows also exercise the documented inert behavior of unmet prerequisites.
ACTIVE = [
    dict(
        row,
        DRF_API_LOGGER_DATABASE=1,
        DRF_API_LOGGER_SIGNAL=1,
        DRF_API_LOGGER_METHODS=0,
        DRF_API_LOGGER_STATUS_CODES=0,
        DRF_API_LOGGER_SKIP_URL_NAME=0,
        DRF_API_LOGGER_SKIP_NAMESPACE=0,
    )
    for row in CASES
]


class NativeInteractions(SimpleTestCase):
    databases = frozenset({"default", "contract_logs"})

    def test_every_public_flag_and_pair_has_a_case(self):
        inventory = json.loads(
            (Path(__file__).with_name("flag_contracts.json")).read_text()
        )
        self.assertEqual(set(LEVELS), set(inventory))
        for a, b in combinations(LEVELS, 2):
            self.assertEqual(
                {(r[a], r[b]) for r in CASES}, set(product((0, 1), repeat=2)), (a, b)
            )

    def exercise(self, protocol, levels):
        options = {key: LEVELS[key][index] for key, index in levels.items()}
        prometheus.reset_prometheus_recorder_for_tests()
        self.addCleanup(prometheus.reset_prometheus_recorder_for_tests)
        rules.reset_security_rule_state_for_tests()
        self.addCleanup(rules.reset_security_rule_state_for_tests)
        f = NativeFixture(self, protocol, options)
        with patch("drf_api_logger.insert_log_into_database.signal.signal"):
            worker = InsertLogIntoDatabase()
        f.stack.enter_context(patch("drf_api_logger.apps.LOGGER_THREAD", worker))
        events, _ = f.request(body=b'{"password":"pair-secret","account":"visible"}')
        admitted = not any(
            options["DRF_API_LOGGER_" + key]
            for key in ("METHODS", "STATUS_CODES", "SKIP_URL_NAME", "SKIP_NAMESPACE")
        )
        self.assertEqual(
            len(events), int(admitted and options["DRF_API_LOGGER_SIGNAL"])
        )
        self.assertNotIn("pair-secret", json.dumps(events, default=str))
        expected = int(admitted and options["DRF_API_LOGGER_DATABASE"])
        self.assertEqual(
            worker._queue.qsize() + worker.get_status()["dropped_count"], expected
        )
        flush_thread = get_ident()
        test_using = Mock()
        real_using = APILogsModel.objects.using

        def using(alias):
            # The app's background worker can flush while this test worker runs.
            return test_using(alias) if get_ident() == flush_thread else real_using(alias)

        with patch.object(APILogsModel.objects, "using", using):
            worker._start_bulk_insertion()
        if expected and not worker.get_status()["dropped_count"]:
            test_using.assert_called_once_with(options["DRF_API_LOGGER_DEFAULT_DATABASE"])
        else:
            test_using.assert_not_called()
        self.assertEqual(worker.get_status()["queue_bytes"], 0)
        f.stack.close()


for _protocol in ("wsgi", "asgi"):
    for _index, _levels in enumerate(CASES + ACTIVE):

        def test(self, protocol=_protocol, levels=_levels):
            self.exercise(protocol, levels)

        test.__name__ = f"test_{_protocol}__pairwise_{_index:03d}"
        test.contract = {
            "framework": "django",
            "protocol": _protocol,
            "flag": "interaction.pairwise",
            "aspect": "interaction",
            "levels": _levels,
        }
        setattr(NativeInteractions, test.__name__, test)
