from types import SimpleNamespace

from django.test import RequestFactory, SimpleTestCase, override_settings

from drf_api_logger.policy import (
    LoggingPolicyDecision,
    build_policy_context,
    evaluate_logging_policy,
)


def decision_callback(context):
    return LoggingPolicyDecision(signal=False, reason="typed-decision")


def invalid_callback(context):
    return "ignored"


class PolicyBoundaries(SimpleTestCase):
    def test_response_status_wins_over_stale_metadata(self):
        request = RequestFactory().get("/")
        for status in (100, 199, 200, 299, 400, 500, 599):
            with self.subTest(status=status):
                result = build_policy_context(
                    request,
                    SimpleNamespace(status_code=status),
                    correlation_context={"status_class": "unknown"},
                    low_cardinality={"status_class": "unknown"},
                )
                self.assertEqual(result["status_class"], f"{status // 100}xx")

    def test_absent_or_invalid_response_retains_metadata_fallback(self):
        request = RequestFactory().get("/")
        for response in (
            None,
            SimpleNamespace(status_code=0),
            SimpleNamespace(status_code=600),
            SimpleNamespace(status_code="invalid"),
        ):
            for correlation, low, expected in (
                ({}, {}, None),
                ({}, {"status_class": "4xx"}, "4xx"),
                ({"status_class": "5xx"}, {"status_class": "4xx"}, "5xx"),
            ):
                with self.subTest(response=response, correlation=correlation, low=low):
                    result = build_policy_context(
                        request,
                        response,
                        correlation_context=correlation,
                        low_cardinality=low,
                    )
                    self.assertEqual(result["status_class"], expected)
                    self.assertIsNone(result["view_name"])

    def test_plain_function_view_name_is_preserved(self):
        result = build_policy_context(
            RequestFactory().get("/"),
            resolver_match=SimpleNamespace(func=invalid_callback),
        )
        self.assertEqual(
            result["view_name"], "tests.test_policy_boundaries.invalid_callback"
        )

    def test_invalid_rules_retain_default_and_callback_return_contract(self):
        request = RequestFactory().get("/")
        with override_settings(
            DRF_API_LOGGER_POLICY={
                "default": {"response_body": False},
                "rules": "invalid",
            }
        ):
            self.assertFalse(evaluate_logging_policy(request).response_body)
            with override_settings(
                DRF_API_LOGGER_POLICY_FUNC="tests.test_policy_boundaries.invalid_callback"
            ):
                self.assertFalse(evaluate_logging_policy(request).response_body)
            with override_settings(
                DRF_API_LOGGER_POLICY_FUNC="tests.test_policy_boundaries.decision_callback"
            ):
                decision = evaluate_logging_policy(request)
                self.assertFalse(decision.signal)
                self.assertTrue(decision.response_body)
                self.assertEqual(decision.reason, "typed-decision")
