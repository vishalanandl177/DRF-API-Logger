"""Native security nested contracts through real requests and rule dispatch."""

from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from drf_api_logger.configuration import check_configuration
from drf_api_logger.metrics import prometheus, rules, security
from tests.contract_fixtures import NativeFixture


def identified_user(get_response):
    def middleware(request):
        request.user = SimpleNamespace(is_authenticated=True, pk="opaque-fixture-user")
        return get_response(request)

    return middleware


class SecurityCertification(SimpleTestCase):
    databases = frozenset({"default"})

    def fixture(self, protocol, parent, value):
        prometheus.reset_prometheus_recorder_for_tests()
        self.addCleanup(prometheus.reset_prometheus_recorder_for_tests)
        rules.reset_security_rule_state_for_tests()
        self.addCleanup(rules.reset_security_rule_state_for_tests)
        f = NativeFixture(
            self,
            protocol,
            {
                "MIDDLEWARE": [
                    "tests.test_security_certification.identified_user",
                    "drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware",
                ],
                "DRF_API_LOGGER_METRICS_ENABLED": True,
                "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
                parent: value,
            },
        )
        contexts = []

        def observe(context, **kwargs):
            contexts.append(context)
            return security.evaluate_security_signals(context, **kwargs)

        f.stack.enter_context(
            patch(
                "drf_api_logger.middleware.api_logger_middleware.evaluate_security_signals",
                side_effect=observe,
            )
        )
        return f, contexts

    def actor(self, protocol, key):
        config = {}
        f, contexts = self.fixture(
            protocol, "DRF_API_LOGGER_SECURITY_ACTOR_TRACKING", config
        )
        f.request()
        baseline = contexts[-1].actor_fingerprint
        self.assertRegex(baseline, "^[a-f0-9]{32}$")
        config[key] = "hmac_fingerprint" if key == "strategy" else True
        f.request()
        self.assertEqual(contexts[-1].actor_fingerprint, baseline)
        if key == "strategy":
            config[key] = "unsupported"
            self.assertTrue(
                any(
                    "ACTOR_TRACKING" in error.msg for error in check_configuration(None)
                )
            )
            f.request()
            self.assertEqual(contexts[-1].actor_fingerprint, baseline)
        else:
            config[key] = False
            f.request()
            self.assertNotEqual(contexts[-1].actor_fingerprint, baseline)
            if key == "enabled":
                self.assertIsNone(contexts[-1].actor_fingerprint)
            config[key] = "False"
            self.assertTrue(
                any(
                    "ACTOR_TRACKING" in error.msg for error in check_configuration(None)
                )
            )
            f.request()
            self.assertEqual(contexts[-1].actor_fingerprint, baseline)

    def inspection(self, protocol, key):
        config = {}
        f, contexts = self.fixture(
            protocol, "DRF_API_LOGGER_SECURITY_BODY_INSPECTION", config
        )
        f.request()
        baseline = (contexts[-1].request_body_sample, contexts[-1].response_body_sample)
        default = {
            "enabled": True,
            "max_body_bytes": 8192,
            "inspect_request_body": True,
            "inspect_response_body": False,
        }[key]
        config[key] = default
        f.request()
        self.assertEqual(
            (contexts[-1].request_body_sample, contexts[-1].response_body_sample),
            baseline,
        )
        config[key] = 1 if key == "max_body_bytes" else not default
        f.request()
        after = contexts[-1]
        if key == "max_body_bytes":
            self.assertEqual(after.request_body_sample, b"{")
            for boundary in (0, 20, 21, 22):
                config[key] = boundary
                f.request()
                self.assertEqual(
                    contexts[-1].request_body_sample,
                    b'{"account":"visible"}'[:boundary],
                )
            config[key] = -1
            f.request()
            self.assertEqual(contexts[-1].request_body_sample, baseline[0])
        elif key == "inspect_response_body":
            self.assertEqual(after.response_body_sample, b'{"account":"visible"}')
        else:
            self.assertIsNone(after.request_body_sample)
        if key != "max_body_bytes":
            config[key] = "False"
            self.assertTrue(
                any(
                    "BODY_INSPECTION" in error.msg
                    for error in check_configuration(None)
                )
            )
            f.request()
            expected = (
                contexts[-1].response_body_sample
                if key == "inspect_response_body"
                else contexts[-1].request_body_sample
            )
            self.assertEqual(expected, b'{"account":"visible"}')

    def group(self, protocol, key):
        config = {}
        f, _ = self.fixture(protocol, "DRF_API_LOGGER_SECURITY_RULES", config)
        selected = [rule for group, rule in rules.RULES if group == key]
        self.assertTrue(selected)
        seen = []
        for rule in selected:
            f.stack.enter_context(
                patch.object(
                    rule,
                    "evaluate",
                    side_effect=lambda context: seen.append(context) or [],
                )
            )
        enabled = key != "business_logic_hooks"
        f.request()
        self.assertEqual(len(seen), len(selected) * enabled)
        config[key] = enabled
        seen.clear()
        f.request()
        self.assertEqual(len(seen), len(selected) * enabled)
        config[key] = not enabled
        seen.clear()
        f.request()
        self.assertEqual(len(seen), len(selected) * (not enabled))
        config[key] = "False"
        seen.clear()
        f.request()
        self.assertEqual(len(seen), len(selected))
        config[key] = None
        seen.clear()
        f.request()
        self.assertEqual(seen, [])

    def callback(self, protocol, key):
        result = {}
        f, contexts = self.fixture(
            protocol,
            "DRF_API_LOGGER_SECURITY_CONTEXT_GETTER",
            lambda *args, **kwargs: result,
        )
        f.request()
        self.assertNotIn(key, contexts[-1].business_context)
        value = True if key == "is_sensitive_route" else "first"
        result[key] = value
        f.request()
        self.assertEqual(contexts[-1].business_context, {key: value})
        result[key] = False if key == "is_sensitive_route" else "second"
        f.request()
        self.assertEqual(contexts[-1].business_context, {key: result[key]})
        result[key] = "True" if key == "is_sensitive_route" else "private\ntext"
        result["password"] = "never-export"
        f.request()
        self.assertEqual(
            contexts[-1].business_context,
            {key: False if key == "is_sensitive_route" else "unknown"},
        )
        self.assertNotIn("never-export", str(f.events))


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
    setattr(SecurityCertification, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _parent, _keys, _method in (
        (
            "DRF_API_LOGGER_SECURITY_ACTOR_TRACKING",
            (
                "enabled",
                "strategy",
                "include_ip",
                "include_user_id",
                "include_user_agent_family",
            ),
            "actor",
        ),
        (
            "DRF_API_LOGGER_SECURITY_BODY_INSPECTION",
            (
                "enabled",
                "max_body_bytes",
                "inspect_request_body",
                "inspect_response_body",
            ),
            "inspection",
        ),
        ("DRF_API_LOGGER_SECURITY_RULES", security.enabled_rules(), "group"),
        (
            "DRF_API_LOGGER_SECURITY_CONTEXT_GETTER",
            (
                "actor_type",
                "business_action",
                "resource_type",
                "flow_name",
                "is_sensitive_route",
            ),
            "callback",
        ),
    ):
        for _key in _keys:
            add_case(_protocol, _parent, _key, _method)
