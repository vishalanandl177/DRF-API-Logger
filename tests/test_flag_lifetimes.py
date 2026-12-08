"""Keep the same real handler across settings changes to expose read lifetimes."""

from unittest.mock import Mock, patch

from asgiref.sync import async_to_sync
from django.test import AsyncClient, Client, SimpleTestCase, override_settings

from drf_api_logger import API_LOGGER_SIGNAL
from tests.flag_urls import observed_contexts
from tests.test_flag_contracts import BASE, NATIVE_REQUEST_FLAGS


def first_actor(request):
    return {"actor_id": "first"}


def second_actor(request):
    return {"actor_id": "second"}


def first_trace():
    return "first"


def second_trace():
    return "second"


def first_policy(context):
    return {"response_body": True}


def second_policy(context):
    return {"response_body": False}


class NativeLifetimeContracts(SimpleTestCase):
    databases = frozenset({"default"})

    def exercise(self, protocol, suffix):
        values = {
            "DATABASE": (True, False),
            "SIGNAL": (True, False),
            "METHODS": (["POST"], ["GET"]),
            "STATUS_CODES": ([201], [400]),
            "SKIP_URL_NAME": ([], ["echo"]),
            "SKIP_NAMESPACE": ([], ["contract"]),
            "PATH_TYPE": ("FULL_PATH", "ABSOLUTE"),
            "EXCLUDE_KEYS": (["account"], ["other"]),
            "CONTENT_TYPES": (["text/plain"], []),
            "MAX_REQUEST_BODY_SIZE": (100, 0),
            "MAX_RESPONSE_BODY_SIZE": (100, 0),
            "ENABLE_CORRELATION": (True, False),
            "ENABLE_LOGGING_CONTEXT": (True, False),
            "CORRELATION_REQUEST_ID_HEADERS": (["X-First"], ["X-Second"]),
            "CORRELATION_TRACE_ID_HEADERS": (["X-First"], ["X-Second"]),
            "CORRELATION_CONTEXT_FUNC": (
                "tests.test_flag_lifetimes.first_actor",
                "tests.test_flag_lifetimes.second_actor",
            ),
            "ENABLE_TRACING": (True, False),
            "TRACING_FUNC": (
                "tests.test_flag_lifetimes.first_trace",
                "tests.test_flag_lifetimes.second_trace",
            ),
            "TRACING_ID_HEADER_NAME": ("X-First", "X-Second"),
            "POLICY": (
                {"default": {"response_body": True}},
                {"default": {"response_body": False}},
            ),
            "POLICY_FUNC": (
                "tests.test_flag_lifetimes.first_policy",
                "tests.test_flag_lifetimes.second_policy",
            ),
            "ENABLE_PROFILING": (True, False),
            "PROFILING_SAMPLE_RATE": (1.0, 0.0),
            "PROFILING_SQL_TRACKING": (True, False),
        }
        flag = "DRF_API_LOGGER_" + suffix
        initial, updated = values[suffix]
        options = dict(BASE)
        if "CORRELATION" in suffix or suffix == "ENABLE_LOGGING_CONTEXT":
            options["DRF_API_LOGGER_ENABLE_CORRELATION"] = True
        if "TRACING" in suffix:
            options["DRF_API_LOGGER_ENABLE_TRACING"] = True
        if "PROFILING" in suffix:
            options["DRF_API_LOGGER_ENABLE_PROFILING"] = True
        options[flag] = initial
        body = b'{"account":"visible"}'
        path = "/text/" if suffix == "CONTENT_TYPES" else "/nested/echo/?sql=1"
        events = []
        observed_contexts.clear()

        def listener(**event):
            events.append(event)

        worker = Mock()
        API_LOGGER_SIGNAL.listen += listener
        try:
            with (
                override_settings(**options),
                patch("drf_api_logger.apps.LOGGER_THREAD", worker),
            ):
                client = Client() if protocol == "wsgi" else AsyncClient()
                post = client.post if protocol == "wsgi" else async_to_sync(client.post)
                for change in (False, True):
                    with override_settings(**({flag: updated} if change else {})):
                        response = post(
                            path,
                            data=body,
                            content_type="application/json",
                            headers={
                                "X-First": "first",
                                "X-Second": "second",
                                "X-Request-ID": "fixed",
                            },
                        )
                    self.assertEqual(response.status_code, 201)
                    self.assertEqual(
                        response.content,
                        b"visible" if suffix == "CONTENT_TYPES" else body,
                    )
        finally:
            API_LOGGER_SIGNAL.listen -= listener
        self.assertEqual(len(events), 2)
        before, after = events
        if suffix == "DATABASE":
            self.assertEqual(worker.put_log_data.call_count, 2)
        elif suffix == "EXCLUDE_KEYS":
            self.assertEqual(before["body"]["account"], "***FILTERED***")
            self.assertEqual(after["body"]["account"], "visible")
        elif suffix == "PATH_TYPE":
            self.assertTrue(after["api"].startswith("/nested/"))
        elif suffix == "ENABLE_CORRELATION":
            self.assertIn("correlation", before)
            self.assertNotIn("correlation", after)
        elif suffix == "ENABLE_LOGGING_CONTEXT":
            self.assertEqual(observed_contexts[-1]["request_id"], "fixed")
        elif suffix.startswith("CORRELATION_"):
            key = (
                "actor_id"
                if suffix.endswith("FUNC")
                else "request_id"
                if "REQUEST" in suffix
                else "trace_id"
            )
            self.assertEqual(before["correlation"][key], "first")
            self.assertEqual(after["correlation"][key], "second")
        elif suffix in ("TRACING_FUNC", "TRACING_ID_HEADER_NAME"):
            self.assertEqual(after["tracing_id"], "first")
        elif suffix == "ENABLE_TRACING":
            self.assertTrue(after["tracing_id"])
        elif suffix in ("POLICY", "POLICY_FUNC"):
            self.assertTrue(before["response"])
            self.assertFalse(after["response"])
        elif "PROFILING" in suffix:
            self.assertIn("profiling_data", after)
            if suffix == "PROFILING_SQL_TRACKING":
                self.assertIn("sql", after["profiling_data"])
        elif suffix in ("MAX_REQUEST_BODY_SIZE", "MAX_RESPONSE_BODY_SIZE"):
            self.assertEqual(
                after["body" if "REQUEST" in suffix else "response"],
                {"account": "visible"},
            )


def add_case(protocol, suffix):
    def test(self):
        self.exercise(protocol, suffix)

    test.__name__ = f"test_{protocol}__{suffix}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": "DRF_API_LOGGER_" + suffix,
        "aspect": "lifetime",
        "additional_aspects": ["application_invariants"],
    }
    setattr(NativeLifetimeContracts, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _suffix in NATIVE_REQUEST_FLAGS:
        add_case(_protocol, _suffix)
