"""Native flag behavior through Django's real WSGI and ASGI client handlers."""

from dataclasses import fields
from unittest.mock import Mock, patch

from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from django.conf import settings as django_settings
from django.core.handlers.asgi import ASGIHandler
from django.core.handlers.wsgi import WSGIHandler
from django.test import (
    AsyncClient,
    Client,
    RequestFactory,
    SimpleTestCase,
    override_settings,
)

from drf_api_logger import API_LOGGER_SIGNAL
from drf_api_logger.logging_context import get_correlation_context
from tests.flag_urls import observed_contexts


def tracing_callback():
    return "contract-trace"


def context_callback(request):
    return {"actor_id": "opaque-actor", "password": "must-not-escape"}


def policy_callback(context):
    return {"response_body": False, "reason": "contract"}


BASE = {
    "ROOT_URLCONF": "tests.flag_urls",
    "MIDDLEWARE": [
        "drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware"
    ],
    "DRF_API_LOGGER_DATABASE": False,
    "DRF_API_LOGGER_SIGNAL": True,
    "DRF_API_LOGGER_ENABLE_TRACING": False,
    "DRF_API_LOGGER_ENABLE_CORRELATION": False,
    "DRF_API_LOGGER_ENABLE_LOGGING_CONTEXT": False,
    "DRF_API_LOGGER_ENABLE_PROFILING": False,
    "DRF_API_LOGGER_METRICS_ENABLED": False,
    "DRF_API_LOGGER_POLICY": None,
}


class NativeAdapterContracts(SimpleTestCase):
    databases = frozenset({"default"})

    def request(
        self,
        protocol,
        settings=None,
        path="/echo/",
        body=b'{"ok":1}',
        headers=None,
        omit=(),
    ):
        events = []
        observed_contexts.clear()

        def listener(**event):
            events.append(event)

        worker = Mock()
        API_LOGGER_SIGNAL.listen += listener
        try:
            with (
                override_settings(**{**BASE, **(settings or {})}),
                patch("drf_api_logger.apps.LOGGER_THREAD", worker),
            ):
                for name in omit:
                    if hasattr(django_settings, name):
                        delattr(django_settings, name)
                if protocol == "wsgi":
                    response = Client().post(
                        path,
                        data=body,
                        content_type="application/json",
                        headers=headers or {},
                    )
                else:
                    response = async_to_sync(AsyncClient().post)(
                        path,
                        data=body,
                        content_type="application/json",
                        headers=headers or {},
                    )
                self.assertEqual(response.status_code, 201)
                self.assertEqual(
                    response.content, b"visible" if path == "/text/" else body
                )
        finally:
            API_LOGGER_SIGNAL.listen -= listener
        self.assertEqual(get_correlation_context(), {})
        return events, worker.put_log_data.call_args_list, list(observed_contexts)

    def trusted_proxy_contract(self, protocol):
        flag = "DRF_API_LOGGER_TRUSTED_PROXIES"
        headers = {"X-Forwarded-For": "192.0.2.9, 198.51.100.8, 127.0.0.2"}
        for options, expected in (
            ({}, "192.0.2.9"),
            ({flag: []}, "127.0.0.1"),
            ({flag: ["127.0.0.0/8"]}, "198.51.100.8"),
            ({flag: ["invalid"]}, "127.0.0.1"),
        ):
            events, _, _ = self.request(protocol, options, headers=headers)
            self.assertEqual(events[0]["client_ip_address"], expected)

    def test_trusted_proxies_wsgi(self):
        self.trusted_proxy_contract("wsgi")

    def test_trusted_proxies_asgi(self):
        self.trusted_proxy_contract("asgi")

    for protocol, case in (("wsgi", test_trusted_proxies_wsgi), ("asgi", test_trusted_proxies_asgi)):
        case.contract = {
            "flag": "DRF_API_LOGGER_TRUSTED_PROXIES",
            "framework": "django",
            "protocol": protocol,
            "aspect": "behavior",
            "additional_aspects": ["default", "invalid_boundary", "lifetime", "application_invariants"],
        }
    del case, protocol

    def structured_body_contract(self, protocol):
        flag = "DRF_API_LOGGER_STRUCTURED_ONLY"
        for value, expected in ((None, "visible"), (True, ""), (False, "visible"), ("invalid", "visible")):
            options = {"DRF_API_LOGGER_CONTENT_TYPES": ["text/plain"]}
            if value is not None:
                options[flag] = value
            events, _, _ = self.request(protocol, options, path="/text/")
            self.assertEqual(events[0]["response"], expected)

        from tests.contract_fixtures import NativeFixture

        fixture = NativeFixture(self, protocol, {flag: True, "DRF_API_LOGGER_CONTENT_TYPES": ["text/plain"]})
        fixture.post("/text/", data=b"{}", content_type="application/json")
        with override_settings(**{flag: False}):
            fixture.post("/text/", data=b"{}", content_type="application/json")
        self.assertEqual([event["response"] for event in fixture.events], ["", ""])

    def test_wsgi_structured_only(self):
        self.structured_body_contract("wsgi")

    def test_asgi_structured_only(self):
        self.structured_body_contract("asgi")

    for protocol, case in (("wsgi", test_wsgi_structured_only), ("asgi", test_asgi_structured_only)):
        case.contract = {
            "flag": "DRF_API_LOGGER_STRUCTURED_ONLY", "framework": "django", "protocol": protocol,
            "aspect": "behavior", "additional_aspects": ["default", "invalid_boundary", "lifetime", "application_invariants"],
        }
    del case, protocol

    def exercise(self, protocol, flag):
        if flag in ("DRF_API_LOGGER_DATABASE", "DRF_API_LOGGER_SIGNAL"):
            for value in (False, True):
                events, calls, _ = self.request(protocol, {flag: value})
                self.assertEqual(
                    len(calls), int(value) if flag.endswith("DATABASE") else 0
                )
                self.assertEqual(
                    len(events), int(value) if flag.endswith("SIGNAL") else 1
                )
        elif flag in (
            "DRF_API_LOGGER_METHODS",
            "DRF_API_LOGGER_STATUS_CODES",
            "DRF_API_LOGGER_SKIP_URL_NAME",
            "DRF_API_LOGGER_SKIP_NAMESPACE",
        ):
            values = {
                "DRF_API_LOGGER_METHODS": (["GET"], ["POST"]),
                "DRF_API_LOGGER_STATUS_CODES": ([200], [201]),
                "DRF_API_LOGGER_SKIP_URL_NAME": (["echo"], ["unrelated"]),
                "DRF_API_LOGGER_SKIP_NAMESPACE": (["contract"], ["unrelated"]),
            }
            for index, value in enumerate(values[flag]):
                events, _, _ = self.request(
                    protocol,
                    {flag: value},
                    path="/nested/echo/" if flag.endswith("NAMESPACE") else "/echo/",
                )
                self.assertEqual(len(events), index)
        elif flag == "DRF_API_LOGGER_PATH_TYPE":
            for value in ("ABSOLUTE", "FULL_PATH", "RAW_URI", "invalid"):
                events, _, _ = self.request(
                    protocol, {flag: value}, path="/echo/?token=hidden"
                )
                url = events[0]["api"]
                self.assertNotIn("hidden", url)
                self.assertIn("***FILTERED***", url)
                self.assertEqual(
                    url.startswith("http://testserver"), value != "FULL_PATH"
                )
        elif flag == "DRF_API_LOGGER_EXCLUDE_KEYS":
            for keys in ([], ["contract_private"]):
                events, _, _ = self.request(
                    protocol, {flag: keys}, body=b'{"contract_private":"fixture"}'
                )
                self.assertEqual(
                    events[0]["body"]["contract_private"],
                    "***FILTERED***" if keys else "fixture",
                )
        elif flag == "DRF_API_LOGGER_CONTENT_TYPES":
            for value in ([], [" TEXT/PLAIN; charset=utf-8 "]):
                events, _, _ = self.request(protocol, {flag: value}, path="/text/")
                self.assertEqual(len(events), bool(value))
                events, _, _ = self.request(protocol, {flag: value})
                self.assertEqual(len(events), 1)  # additions never replace built-ins
        elif flag in (
            "DRF_API_LOGGER_MAX_REQUEST_BODY_SIZE",
            "DRF_API_LOGGER_MAX_RESPONSE_BODY_SIZE",
        ):
            key = "body" if "REQUEST" in flag else "response"
            for value in (-1, 0, 7, 8, 9):
                events, _, _ = self.request(protocol, {flag: value})
                if 0 <= value < 8:
                    self.assertIn("truncated", events[0][key])
                else:
                    self.assertEqual(events[0][key], {"ok": 1})
        elif flag in (
            "DRF_API_LOGGER_ENABLE_CORRELATION",
            "DRF_API_LOGGER_ENABLE_LOGGING_CONTEXT",
        ):
            for value in (False, True):
                events, _, contexts = self.request(
                    protocol,
                    {"DRF_API_LOGGER_ENABLE_CORRELATION": True, flag: value},
                    headers={"X-Request-ID": "opaque"},
                )
                if flag.endswith("CORRELATION"):
                    self.assertEqual("correlation" in events[0], value)
                else:
                    self.assertEqual(
                        contexts[0].get("request_id"), "opaque" if value else None
                    )
        elif flag in (
            "DRF_API_LOGGER_CORRELATION_REQUEST_ID_HEADERS",
            "DRF_API_LOGGER_CORRELATION_TRACE_ID_HEADERS",
            "DRF_API_LOGGER_CORRELATION_CONTEXT_FUNC",
        ):
            value = (
                "tests.test_flag_contracts.context_callback"
                if flag.endswith("FUNC")
                else ["X-Contract", "X-Second"]
            )
            events, _, _ = self.request(
                protocol,
                {"DRF_API_LOGGER_ENABLE_CORRELATION": True, flag: value},
                headers={"X-Contract": "opaque", "X-Second": "second"},
            )
            context = events[0]["correlation"]
            key = (
                "actor_id"
                if flag.endswith("FUNC")
                else "request_id"
                if "REQUEST" in flag
                else "trace_id"
            )
            self.assertEqual(
                context[key], "opaque-actor" if flag.endswith("FUNC") else "opaque"
            )
            self.assertNotIn("must-not-escape", str(events))
        elif flag in (
            "DRF_API_LOGGER_ENABLE_TRACING",
            "DRF_API_LOGGER_TRACING_FUNC",
            "DRF_API_LOGGER_TRACING_ID_HEADER_NAME",
        ):
            options = {"DRF_API_LOGGER_ENABLE_TRACING": True}
            options.update(
                {
                    flag: {
                        "DRF_API_LOGGER_ENABLE_TRACING": True,
                        "DRF_API_LOGGER_TRACING_FUNC": "tests.test_flag_contracts.tracing_callback",
                        "DRF_API_LOGGER_TRACING_ID_HEADER_NAME": "X-Trace",
                    }[flag]
                }
            )
            events, _, _ = self.request(
                protocol, options, headers={"X-Trace": "header-trace"}
            )
            trace = events[0]["tracing_id"]
            if flag.endswith("FUNC"):
                self.assertEqual(trace, "contract-trace")
            elif flag.endswith("HEADER_NAME"):
                self.assertEqual(trace, "header-trace")
            else:
                self.assertTrue(trace)
                events, _, _ = self.request(protocol, {flag: False})
                self.assertNotIn("tracing_id", events[0])
        elif flag in ("DRF_API_LOGGER_POLICY", "DRF_API_LOGGER_POLICY_FUNC"):
            value = (
                {"default": {"response_body": False}}
                if flag.endswith("POLICY")
                else "tests.test_flag_contracts.policy_callback"
            )
            events, _, _ = self.request(protocol, {flag: value})
            self.assertNotEqual(events[0]["response"], {"ok": 1})
            self.assertEqual(events[0]["body"], {"ok": 1})
        elif flag in (
            "DRF_API_LOGGER_ENABLE_PROFILING",
            "DRF_API_LOGGER_PROFILING_SAMPLE_RATE",
            "DRF_API_LOGGER_PROFILING_SQL_TRACKING",
        ):
            for value in (
                (False, True)
                if flag != "DRF_API_LOGGER_PROFILING_SAMPLE_RATE"
                else (0, 1)
            ):
                events, _, _ = self.request(
                    protocol,
                    {"DRF_API_LOGGER_ENABLE_PROFILING": True, flag: value},
                    path="/echo/?sql=1",
                )
                event = events[0]
                if flag.endswith("SQL_TRACKING"):
                    self.assertEqual("sql" in event["profiling_data"], value)
                else:
                    self.assertEqual("profiling_data" in event, bool(value))
        else:
            raise AssertionError("missing native contract: " + flag)


NATIVE_REQUEST_FLAGS = (
    "DATABASE",
    "SIGNAL",
    "METHODS",
    "STATUS_CODES",
    "SKIP_URL_NAME",
    "SKIP_NAMESPACE",
    "PATH_TYPE",
    "EXCLUDE_KEYS",
    "CONTENT_TYPES",
    "MAX_REQUEST_BODY_SIZE",
    "MAX_RESPONSE_BODY_SIZE",
    "ENABLE_CORRELATION",
    "ENABLE_LOGGING_CONTEXT",
    "CORRELATION_REQUEST_ID_HEADERS",
    "CORRELATION_TRACE_ID_HEADERS",
    "CORRELATION_CONTEXT_FUNC",
    "ENABLE_TRACING",
    "TRACING_FUNC",
    "TRACING_ID_HEADER_NAME",
    "POLICY",
    "POLICY_FUNC",
    "ENABLE_PROFILING",
    "PROFILING_SAMPLE_RATE",
    "PROFILING_SQL_TRACKING",
)


def add_native(protocol, suffix):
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
    setattr(NativeAdapterContracts, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _suffix in NATIVE_REQUEST_FLAGS:
        add_native(_protocol, _suffix)


class NativeUniversalRejection(SimpleTestCase):
    def reject(self, protocol, field):
        from api_logger import LoggerConfig

        default = field.default
        if type(default) is bool:
            value = not default
        elif type(default) is int:
            value = default + 1
        elif type(default) is float:
            value = 0.5 if field.name == "sample_rate" else default + 0.5
        elif type(default) is tuple:
            value = {
                "status_codes": [201],
                "methods": ["POST"],
                "exclude_paths": ["/contract"],
                "exclude_path_prefixes": ["/contract/"],
            }.get(field.name, ["X-Contract"])
        else:
            value = {"default": {"log": False}}
        self.reject_config(protocol, LoggerConfig(**{field.name: value}))

    def reject_config(self, protocol, config):
        from api_logger import instrument

        with override_settings(**BASE):
            handler = WSGIHandler() if protocol == "wsgi" else ASGIHandler()
            self.assertIs(instrument(handler), handler)
            with self.assertRaisesRegex(ValueError, "native DRF_API_LOGGER"):
                instrument(handler, config=config)
            self.assertIs(instrument(handler), handler)
            body = b'{"ok":1}'
            if protocol == "wsgi":
                request = RequestFactory().post(
                    "/echo/", body, content_type="application/json"
                )
                start = Mock()
                response = handler(request.environ, start)
                try:
                    self.assertEqual(start.call_args.args[0], "201 Created")
                    self.assertEqual(b"".join(response), body)
                finally:
                    response.close()
            else:
                async_to_sync(self.healthy_asgi)(handler, body)

    async def healthy_asgi(self, handler, body):
        request = ApplicationCommunicator(
            handler,
            {
                "type": "http",
                "method": "POST",
                "path": "/echo/",
                "scheme": "http",
                "query_string": b"",
                "headers": [
                    (b"host", b"testserver"),
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
                "http_version": "1.1",
                "server": ("testserver", 80),
                "client": ("127.0.0.1", 1000),
            },
        )
        await request.send_input({"type": "http.request", "body": body})
        start = await request.receive_output()
        self.assertEqual((start["type"], start["status"]), ("http.response.start", 201))
        response = await request.receive_output()
        self.assertEqual(
            (response["type"], response["body"]), ("http.response.body", body)
        )
        await request.wait()


def add_universal_rejection(protocol, field):
    def test(self):
        self.reject(protocol, field)

    test.__name__ = f"test_{protocol}__{field.name}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": field.name,
        "aspect": "unsupported_rejection",
    }
    setattr(NativeUniversalRejection, test.__name__, test)


def universal_policy_cases():
    from api_logger.policy import BOOL_KEYS

    decisions = dict.fromkeys(BOOL_KEYS, False)
    decisions.update(mask_keys=["account"], reason="fixture")
    selectors = {
        "method": "POST",
        "methods": ["POST"],
        "path_prefix": "/echo/",
        "route": "/echo/",
        "routes": ["/echo/"],
        "status_code": 201,
        "status_codes": [201],
        "status_class": "2xx",
        "status_classes": ["2xx"],
    }
    rule = {"match": {"method": "POST"}, "set": {"log": False}}
    yield "policy.default", {"default": {"log": False}}
    yield "policy.rules", {"rules": [rule]}
    yield "policy.rules[].match", {"rules": [{"match": rule["match"]}]}
    yield "policy.rules[].set", {"rules": [{"set": rule["set"]}]}
    for name, value in sorted(decisions.items()):
        yield "policy.default." + name, {"default": {name: value}}
        yield "policy.rules[].set." + name, {"rules": [{"set": {name: value}}]}
    for name, value in selectors.items():
        yield "policy.rules[].match." + name, {"rules": [{"match": {name: value}}]}


def add_policy_rejection(protocol, flag, policy):
    def test(self):
        self.reject_config(protocol, LoggerConfig(policy=policy))

    suffix = flag.replace("[]", "").replace(".", "__")
    test.__name__ = f"test_{protocol}__{suffix}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": flag,
        "aspect": "unsupported_rejection",
    }
    setattr(NativeUniversalRejection, test.__name__, test)


try:
    from api_logger import LoggerConfig
except ImportError:
    LoggerConfig = None
if LoggerConfig is not None:
    for _protocol in ("wsgi", "asgi"):
        for _field in fields(LoggerConfig):
            add_universal_rejection(_protocol, _field)
        for _flag, _policy in universal_policy_cases():
            add_policy_rejection(_protocol, _flag, _policy)
