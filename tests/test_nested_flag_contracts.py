from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings

from drf_api_logger.metrics import rules, security
from drf_api_logger.middleware.api_logger_middleware import APILoggerMiddleware
from drf_api_logger.policy import MATCH_RULE_KEYS, LoggingPolicyDecision
from tests import test_flag_contracts as native


class NativePolicyContracts(SimpleTestCase):
    databases = frozenset({"default"})
    request = native.NativeAdapterContracts.request

    def test_status_policy_is_independent_of_correlation(self):
        for protocol in ("wsgi", "asgi"):
            for correlation in (False, True):
                for selector in ("status_class", "status_classes"):
                    with self.subTest(
                        protocol=protocol, correlation=correlation, selector=selector
                    ):
                        events, queued, _ = self.request(
                            protocol,
                            {
                                "DRF_API_LOGGER_DATABASE": True,
                                "DRF_API_LOGGER_ENABLE_CORRELATION": correlation,
                                "DRF_API_LOGGER_POLICY": {
                                    "rules": [
                                        {
                                            selector: ["2xx"]
                                            if selector.endswith("classes")
                                            else "2xx",
                                            "log": False,
                                        }
                                    ]
                                },
                            },
                        )
                        self.assertEqual((events, queued), ([], []))

    def decision(self, protocol, position, key):
        value = (
            ["account"]
            if key == "mask_keys"
            else "contract-reason"
            if key == "reason"
            else key == "policy_error"
        )
        policy = (
            {"default": {key: value}}
            if position == "default"
            else {"rules": [{"method": "POST", key: value}]}
        )
        events, queued, _ = self.request(
            protocol,
            {"DRF_API_LOGGER_DATABASE": True, "DRF_API_LOGGER_POLICY": policy},
            body=b'{"account":"private"}',
        )
        if key == "log":
            self.assertEqual((events, queued), ([], []))
        elif key == "signal":
            self.assertEqual(events, [])
            self.assertEqual(len(queued), 1)
        else:
            self.assertEqual(len(events), 1)
            self.assertEqual(len(queued), 0 if key == "database" else 1)
            event = events[0]
            if key in ("headers", "request_body", "response_body"):
                self.assertFalse(
                    event[
                        {"request_body": "body", "response_body": "response"}.get(
                            key, key
                        )
                    ]
                )
            elif key == "mask_keys":
                self.assertEqual(event["body"]["account"], "***FILTERED***")
                self.assertEqual(event["response"]["account"], "***FILTERED***")
            elif key in ("reason", "policy_error"):
                self.assertEqual(event["policy"][key], value)

    def selector(self, protocol, key):
        aliases = {
            alias: canonical
            for canonical, aliases in MATCH_RULE_KEYS.items()
            for alias in aliases
        }
        value = {
            "route": "nested/echo/",
            "url_name": "echo",
            "namespace": "contract",
            "app_name": "contract",
            "view_name": "tests.flag_urls.Echo",
            "method": "POST",
            "status_code": 201,
            "status_class": "2xx",
            "path_prefix": "/nested/",
        }[aliases.get(key, key)]
        for match in (True, False):
            with self.subTest(match=match):
                selected = (
                    value if match else 404 if isinstance(value, int) else "unrelated"
                )
                if key in {aliases[1] for aliases in MATCH_RULE_KEYS.values()}:
                    selected = [selected]
                events, _, _ = self.request(
                    protocol,
                    {
                        "DRF_API_LOGGER_POLICY": {
                            "rules": [{key: selected, "log": False}]
                        }
                    },
                    path="/nested/echo/",
                )
                self.assertEqual(len(events), int(not match))


def add_policy(protocol, position, key):
    def test(self):
        self.selector(protocol, key) if position == "match" else self.decision(
            protocol, position, key
        )

    test.__name__ = f"test_{protocol}__{position}__{key}"
    path = (
        "DRF_API_LOGGER_POLICY."
        + ("default." if position == "default" else "rules[].")
        + key
    )
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": path,
        "aspect": "nested_behavior",
    }
    setattr(NativePolicyContracts, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _position in ("default", "rules"):
        for _key in LoggingPolicyDecision.__dataclass_fields__:
            add_policy(_protocol, _position, _key)
    for _key in [key for aliases in MATCH_RULE_KEYS.values() for key in aliases] + [
        "path_prefix"
    ]:
        add_policy(_protocol, "match", _key)


class NativeSecurityContracts(SimpleTestCase):
    databases = frozenset({"default"})
    request = native.NativeAdapterContracts.request

    def body_inspection(self, protocol, key):
        body = b'{"ok":1}'
        for value in (0, 7, 8, 9) if key == "max_body_bytes" else (False, True):
            with self.subTest(value=value):
                seen = []
                config = {
                    "enabled": True,
                    "inspect_request_body": True,
                    "inspect_response_body": True,
                    "max_body_bytes": 100,
                    key: value,
                }
                with patch(
                    "drf_api_logger.middleware.api_logger_middleware.evaluate_security_signals",
                    side_effect=lambda context, seen=seen, **kw: (
                        seen.append(context) or []
                    ),
                ):
                    self.request(
                        protocol,
                        {
                            "DRF_API_LOGGER_METRICS_ENABLED": True,
                            "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
                            "DRF_API_LOGGER_SECURITY_BODY_INSPECTION": config,
                            "DRF_API_LOGGER_POLICY": {
                                "default": {
                                    "request_body": False,
                                    "response_body": False,
                                }
                            },
                        },
                        body=body,
                    )
                self.assertEqual(len(seen), 1)
                for direction in ("request", "response"):
                    enabled = config["enabled"] and config[f"inspect_{direction}_body"]
                    self.assertEqual(
                        getattr(seen[0], f"{direction}_body_sample"),
                        body[: config["max_body_bytes"]] if enabled else None,
                    )

    def business_result(self, protocol, key):
        for value in (
            (False, True, "True")
            if key == "is_sensitive_route"
            else ("safe-action", "private value\n", "")
        ):
            with self.subTest(value=value):
                seen = []
                with patch(
                    "drf_api_logger.middleware.api_logger_middleware.evaluate_security_signals",
                    side_effect=lambda context, seen=seen, **kw: (
                        seen.append(context) or []
                    ),
                ):
                    events, _, _ = self.request(
                        protocol,
                        {
                            "DRF_API_LOGGER_METRICS_ENABLED": True,
                            "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
                            "DRF_API_LOGGER_SECURITY_CONTEXT_GETTER": lambda *a, value=value, **kw: {
                                key: value,
                                "password": "never-emit",
                            },
                        },
                    )
                expected = (
                    value is True
                    if key == "is_sensitive_route"
                    else value
                    if value == "safe-action"
                    else "unknown"
                )
                self.assertEqual(seen[0].business_context, {key: expected})
                self.assertNotIn("never-emit", str(events))

    def actor(self, key):
        request = RequestFactory().get(
            "/", HTTP_USER_AGENT="Fixture/1", REMOTE_ADDR="127.0.0.1"
        )
        request.user = SimpleNamespace(is_authenticated=True, pk="opaque")
        options = {
            "enabled": True,
            "include_ip": False,
            "include_user_id": False,
            "include_user_agent_family": False,
        }
        for value in (False, True):
            config = {**options, key: value}
            if key == "enabled":
                config["include_ip"] = True
            with override_settings(
                DRF_API_LOGGER_METRICS_ENABLED=True,
                DRF_API_LOGGER_SECURITY_METRICS_ENABLED=True,
                DRF_API_LOGGER_SECURITY_ACTOR_TRACKING=config,
            ):
                result = APILoggerMiddleware(lambda r: None)._actor_fingerprint(request)
            self.assertEqual(result is not None, value)
            if value:
                self.assertRegex(result, "^[a-f0-9]{32}$")

    def rule_group(self, group):
        selected = [(g, rule) for g, rule in rules.RULES if g == group]
        self.assertTrue(selected)
        for enabled in (False, True):
            visited = []

            def evaluate(context, visited=visited):
                visited.append(context)
                return []

            with override_settings(
                DRF_API_LOGGER_SECURITY_RULES={
                    g: enabled if g == group else False
                    for g in security.enabled_rules()
                }
            ):
                from contextlib import ExitStack

                with ExitStack() as stack:
                    for _, rule in selected:
                        stack.enter_context(
                            patch.object(rule, "evaluate", side_effect=evaluate)
                        )
                    security.evaluate_security_signals(object())
            self.assertEqual(len(visited), len(selected) if enabled else 0)


def add_security(parent, key, method):
    def test(self):
        getattr(self, method)(key)

    test.__name__ = f"test_{parent}__{key}"
    test.contract = {
        "framework": "django",
        "protocol": "service",
        "flag": parent + "." + key,
        "aspect": "nested_behavior",
    }
    setattr(NativeSecurityContracts, test.__name__, test)


for _key in ("enabled", "include_ip", "include_user_id", "include_user_agent_family"):
    add_security("DRF_API_LOGGER_SECURITY_ACTOR_TRACKING", _key, "actor")
for _key in security.enabled_rules():
    add_security("DRF_API_LOGGER_SECURITY_RULES", _key, "rule_group")


def add_security_adapter(protocol, parent, key, method):
    def test(self):
        getattr(self, method)(protocol, key)

    test.__name__ = f"test_{protocol}__{parent}__{key}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": parent + "." + key,
        "aspect": "nested_behavior",
    }
    setattr(NativeSecurityContracts, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _key in (
        "enabled",
        "max_body_bytes",
        "inspect_request_body",
        "inspect_response_body",
    ):
        add_security_adapter(
            _protocol,
            "DRF_API_LOGGER_SECURITY_BODY_INSPECTION",
            _key,
            "body_inspection",
        )
    for _key in (
        "actor_type",
        "business_action",
        "resource_type",
        "flow_name",
        "is_sensitive_route",
    ):
        add_security_adapter(
            _protocol, "DRF_API_LOGGER_SECURITY_CONTEXT_GETTER", _key, "business_result"
        )
