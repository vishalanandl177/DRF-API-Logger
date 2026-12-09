"""Native default equivalence and existing invalid-value behavior, not new validation."""

from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from drf_api_logger.configuration import BOOLEAN_SETTINGS, check_configuration
from tests import test_flag_contracts as native

DEFAULTS = {
    "DATABASE": False,
    "SIGNAL": False,
    "METHODS": [],
    "STATUS_CODES": [],
    "SKIP_URL_NAME": [],
    "SKIP_NAMESPACE": [],
    "PATH_TYPE": "ABSOLUTE",
    "EXCLUDE_KEYS": [],
    "CONTENT_TYPES": [],
    "MAX_REQUEST_BODY_SIZE": 32768,
    "MAX_RESPONSE_BODY_SIZE": 65536,
    "ENABLE_CORRELATION": False,
    "ENABLE_LOGGING_CONTEXT": False,
    "CORRELATION_REQUEST_ID_HEADERS": ["X-Request-ID", "X-Correlation-ID"],
    "CORRELATION_TRACE_ID_HEADERS": ["traceparent", "X-Trace-ID"],
    "CORRELATION_CONTEXT_FUNC": None,
    "ENABLE_TRACING": False,
    "TRACING_FUNC": None,
    "TRACING_ID_HEADER_NAME": None,
    "POLICY": None,
    "POLICY_FUNC": None,
    "ENABLE_PROFILING": False,
    "PROFILING_SAMPLE_RATE": 1.0,
    "PROFILING_SQL_TRACKING": True,
}


def stable(event):
    result = {
        key: value
        for key, value in event.items()
        if key not in ("execution_time", "added_on", "profiling_data")
    }
    if "profiling_data" in event:
        result["profile_keys"] = sorted(event["profiling_data"])
    return result


class NativeDefaultContracts(SimpleTestCase):
    databases = frozenset({"default"})
    request = native.NativeAdapterContracts.request

    def defaults(self, protocol, suffix):
        flag = "DRF_API_LOGGER_" + suffix
        options = {}
        if suffix.startswith("CORRELATION_") or suffix == "ENABLE_LOGGING_CONTEXT":
            options["DRF_API_LOGGER_ENABLE_CORRELATION"] = True
        if suffix.startswith("PROFILING_"):
            options["DRF_API_LOGGER_ENABLE_PROFILING"] = True
        if suffix in ("TRACING_FUNC", "TRACING_ID_HEADER_NAME"):
            options["DRF_API_LOGGER_ENABLE_TRACING"] = True
        outcomes = []
        for omitted in (True, False):
            with patch(
                "drf_api_logger.middleware.api_logger_middleware.uuid.uuid4",
                return_value="fixed-uuid",
            ):
                events, queued, contexts = self.request(
                    protocol,
                    {**options, **({} if omitted else {flag: DEFAULTS[suffix]})},
                    headers={"X-Request-ID": "fixed-id", "X-Trace-ID": "fixed-trace"},
                    omit=(flag,) if omitted else (),
                )
            outcomes.append(
                ([stable(event) for event in events], len(queued), contexts)
            )
        self.assertEqual(outcomes[0], outcomes[1])

    def invalid(self, protocol, suffix):
        flag = "DRF_API_LOGGER_" + suffix
        options = {flag: "invalid"}
        if flag in BOOLEAN_SETTINGS:
            with override_settings(**options):
                self.assertTrue(
                    any(flag in error.msg for error in check_configuration(None))
                )
            # Diagnostics do not silently change historical runtime truthiness.
            if suffix in ("ENABLE_LOGGING_CONTEXT",):
                options["DRF_API_LOGGER_ENABLE_CORRELATION"] = True
            if suffix == "PROFILING_SQL_TRACKING":
                options["DRF_API_LOGGER_ENABLE_PROFILING"] = True
            events, queued, contexts = self.request(
                protocol, options, headers={"X-Request-ID": "opaque"}
            )
            self.assertEqual(len(events), 1)
            if suffix == "DATABASE":
                self.assertEqual(len(queued), 1)
            elif suffix == "ENABLE_TRACING":
                self.assertTrue(events[0]["tracing_id"])
            elif suffix == "ENABLE_CORRELATION":
                self.assertEqual(events[0]["correlation"]["request_id"], "opaque")
            elif suffix == "ENABLE_LOGGING_CONTEXT":
                self.assertEqual(contexts[0]["request_id"], "opaque")
            elif suffix in ("ENABLE_PROFILING", "PROFILING_SQL_TRACKING"):
                self.assertIn("profiling_data", events[0])
            return
        if suffix == "TRACING_FUNC":
            with self.assertRaises(ModuleNotFoundError):
                self.request(
                    protocol,
                    {
                        flag: "missing.contract_callback",
                        "DRF_API_LOGGER_ENABLE_TRACING": True,
                    },
                )
            return
        if suffix == "POLICY_FUNC":
            events, queued, _ = self.request(
                protocol,
                {flag: "missing.contract_callback", "DRF_API_LOGGER_DATABASE": True},
            )
            self.assertEqual(events, [])
            self.assertEqual(len(queued), 1)
            self.assertNotIn("missing.contract_callback", str(queued))
            return
        if suffix.startswith("CORRELATION_"):
            options["DRF_API_LOGGER_ENABLE_CORRELATION"] = True
        if suffix == "PROFILING_SAMPLE_RATE":
            options["DRF_API_LOGGER_ENABLE_PROFILING"] = True
        if suffix == "TRACING_ID_HEADER_NAME":
            options["DRF_API_LOGGER_ENABLE_TRACING"] = True
            options[flag] = []
        events, _, _ = self.request(
            protocol, options, headers={"X-Request-ID": "opaque"}
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["body"], {"ok": 1})
        if suffix == "PATH_TYPE":
            self.assertTrue(events[0]["api"].startswith("http://"))
        elif suffix == "PROFILING_SAMPLE_RATE":
            self.assertIn("profiling_data", events[0])
        elif suffix == "CORRELATION_REQUEST_ID_HEADERS":
            self.assertEqual(events[0]["correlation"]["request_id"], "opaque")
        elif suffix == "CORRELATION_CONTEXT_FUNC":
            self.assertNotIn("actor_id", events[0]["correlation"])


def add_case(protocol, suffix, aspect):
    def test(self):
        getattr(self, "defaults" if aspect == "default" else "invalid")(
            protocol, suffix
        )

    test.__name__ = f"test_{protocol}__{suffix}__{aspect}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": "DRF_API_LOGGER_" + suffix,
        "aspect": aspect,
    }
    setattr(NativeDefaultContracts, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _suffix in native.NATIVE_REQUEST_FLAGS:
        for _aspect in ("default", "invalid_boundary"):
            add_case(_protocol, _suffix, _aspect)
