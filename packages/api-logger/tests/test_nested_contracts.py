"""Each declarative policy key is exercised through both supported frameworks."""

import unittest

from contract_fixtures import FrameworkFixture, json_body

from api_logger import LoggerConfig
from api_logger.policy import BOOL_KEYS, SELECTORS


class PolicyContracts(unittest.TestCase):
    def fixture(self, framework, policy):
        fixture = FrameworkFixture(
            framework,
            {
                "capture_headers": True,
                "capture_query": True,
                "capture_client_ip": True,
                "capture_request_body": True,
                "capture_response_body": True,
                "policy": policy,
            },
        )
        self.addCleanup(fixture.finish)
        return fixture

    def decision(self, framework, position, key):
        value = (
            ["account"]
            if key == "mask_keys"
            else "contract-reason"
            if key == "reason"
            else False
        )
        policy = (
            {"default": {key: value}}
            if position == "default"
            else {"rules": [{"match": {"method": "POST"}, "set": {key: value}}]}
        )
        f = self.fixture(framework, policy)
        f.request(
            body=json_body({"account": "private"}), path="/echo/1?account=private"
        )
        if key == "log":
            self.assertEqual(f.runtime.status()["accepted"], 0)
        else:
            event = f.event()
            if key == "reason":
                self.assertEqual(event["policy_reason"], value)
            elif key == "mask_keys":
                self.assertEqual(event["request_body"]["account"], "***FILTERED***")
                self.assertEqual(event["response_body"]["account"], "***FILTERED***")
                self.assertEqual(event["query"], [["account", "***FILTERED***"]])
            elif key == "headers":
                self.assertNotIn("request_headers", event)
                self.assertNotIn("response_headers", event)
            else:
                self.assertNotIn(key, event)
        f.assert_released(self)
        if key in BOOL_KEYS:
            enabled = (
                {"default": {key: True}}
                if position == "default"
                else {"rules": [{"match": {"method": "POST"}, "set": {key: True}}]}
            )
            control = self.fixture(framework, enabled)
            control.request(
                body=json_body({"account": "private"}), path="/echo/1?account=private"
            )
            admitted = control.event()
            if key == "log":
                self.assertEqual(admitted["status_code"], 201)
            elif key == "headers":
                self.assertTrue(admitted["request_headers"])
                self.assertTrue(admitted["response_headers"])
            elif key in ("request_body", "response_body"):
                self.assertEqual(admitted[key], {"account": "private"})
            elif key == "query":
                self.assertEqual(admitted[key], [["account", "private"]])
            else:
                self.assertTrue(admitted["client_ip"])
            control.assert_released(self)
        invalid = (
            {"default": {key: object()}}
            if position == "default"
            else {"rules": [{"set": {key: object()}}]}
        )
        with self.assertRaises((ValueError, TypeError)):
            LoggerConfig(policy=invalid)

    def selector(self, framework, key):
        route = "/echo/<int:item>" if framework == "flask" else "/echo/{item}"
        good, bad = {
            "method": ("POST", "GET"),
            "route": (route, "/unrelated"),
            "status_code": (201, 404),
            "status_class": ("2xx", "4xx"),
            "path_prefix": ("/echo/", "/unrelated/"),
        }[
            {
                "methods": "method",
                "routes": "route",
                "status_codes": "status_code",
                "status_classes": "status_class",
            }.get(key, key)
        ]
        for match, value in ((True, good), (False, bad)):
            with self.subTest(match=match):
                if key in ("methods", "routes", "status_codes", "status_classes"):
                    value = [value]
                f = self.fixture(
                    framework,
                    {"rules": [{"match": {key: value}, "set": {"log": False}}]},
                )
                f.request()
                if match:
                    self.assertEqual(f.runtime.status()["accepted"], 0)
                else:
                    self.assertEqual(f.event()["status_code"], 201)
                f.assert_released(self)
        with self.assertRaises((TypeError, ValueError)):
            LoggerConfig(policy={"rules": [{"match": {key: object()}}]})


def add_case(framework, position, key):
    def test(self):
        if position == "match":
            self.selector(framework, key)
        else:
            self.decision(framework, position, key)

    test.__name__ = f"test_{framework}__{position}__{key}"
    path = (
        "policy.rules[].match." + key
        if position == "match"
        else "policy.default." + key
        if position == "default"
        else "policy.rules[].set." + key
    )
    test.contract = {"framework": framework, "flag": path, "aspect": "nested_behavior",
                     "additional_aspects": ["invalid_boundary", "application_invariants"]}
    setattr(PolicyContracts, test.__name__, test)


for _framework in ("flask", "fastapi"):
    for _position in ("default", "set"):
        for _key in sorted(BOOL_KEYS | {"reason", "mask_keys"}):
            add_case(_framework, _position, _key)
    for _key in sorted(SELECTORS):
        add_case(_framework, "match", _key)
