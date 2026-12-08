"""Observable policy defaults, copied inputs, and container boundaries."""

import unittest

from contract_fixtures import FrameworkFixture

from api_logger import LoggerConfig
from api_logger.policy import BOOL_KEYS, SELECTORS


def stable(event):
    return {
        key: value
        for key, value in event.items()
        if key not in ("timestamp", "duration_seconds", "response_start_seconds")
    }


class PolicyCertification(unittest.TestCase):
    def fixture(self, framework, policy):
        f = FrameworkFixture(
            framework,
            {
                "policy": policy,
                "capture_headers": True,
                "capture_query": True,
                "capture_client_ip": True,
                "capture_request_body": True,
                "capture_response_body": True,
            },
        )
        self.addCleanup(f.finish)
        return f

    def request(self, f):
        if f.framework == "flask":
            f.client.delete_cookie("sessionid", path="/echo")
        else:
            f.client.cookies.clear()
        f.request(
            body=b'{"account":"fixture"}',
            path="/echo/1?account=fixture",
            headers={"X-Request-ID": "fixed"},
        )
        f.assert_released(self)

    def selection(self, framework, key):
        value = {
            "method": "POST",
            "route": "/echo/<int:item>" if framework == "flask" else "/echo/{item}",
            "status_code": 201,
            "status_class": "2xx",
            "path_prefix": "/echo/",
        }[
            {
                "methods": "method",
                "routes": "route",
                "status_codes": "status_code",
                "status_classes": "status_class",
            }.get(key, key)
        ]
        return (
            [value]
            if key in ("methods", "routes", "status_codes", "status_classes")
            else value
        )

    def child(self, framework, position, key, aspect):
        if position == "match":
            rule = {
                "match": {key: self.selection(framework, key)},
                "set": {"log": False},
            }
            policy = {"rules": [rule]}
            if aspect == "default":
                results = []
                for match in ({}, rule["match"]):
                    f = self.fixture(
                        framework,
                        {"rules": [{"match": match, "set": {"reason": "selected"}}]},
                    )
                    self.request(f)
                    results.append(stable(f.event()))
                self.assertEqual(*results)
            else:
                f = self.fixture(framework, policy)
                self.request(f)
                rule["match"].clear()
                rule["match"][key] = [404] if "status_code" in key else ["unrelated"]
                self.request(f)
                self.assertEqual(f.events, [])
                self.assertEqual(f.runtime.status()["accepted"], 0)
            return
        default = [] if key == "mask_keys" else "" if key == "reason" else True
        if aspect == "default":
            results = []
            for mapping in ({}, {key: default}):
                policy = (
                    {"default": mapping}
                    if position == "default"
                    else {"rules": [{"set": mapping}]}
                )
                f = self.fixture(framework, policy)
                self.request(f)
                results.append(stable(f.event()))
            if key == "reason":
                self.assertNotIn("policy_reason", results[0])
                self.assertEqual(results[1].pop("policy_reason"), "")
            self.assertEqual(*results)
        else:
            value = (
                ["account"]
                if key == "mask_keys"
                else "original"
                if key == "reason"
                else False
            )
            mapping = {key: value}
            policy = (
                {"default": mapping}
                if position == "default"
                else {"rules": [{"set": mapping}]}
            )
            f = self.fixture(framework, policy)
            self.request(f)
            before = stable(f.event()) if key != "log" else None
            if key == "mask_keys":
                value.clear()
            else:
                mapping[key] = "changed" if key == "reason" else True
            self.request(f)
            if key == "log":
                self.assertEqual(f.events, [])
                self.assertEqual(f.runtime.status()["accepted"], 0)
            else:
                self.assertEqual(stable(f.event()), before)
                self.assertEqual(len(f.events), 2)

    def container(self, framework, path):
        explicit = {
            "default": {},
            "rules": [],
            "rules[].match": {"rules": [{"match": {}}]},
            "rules[].set": {"rules": [{"set": {}}]},
        }[path]
        if path in ("default", "rules"):
            explicit = {path: explicit}
        events = []
        for policy in ({}, explicit):
            f = self.fixture(framework, policy)
            self.request(f)
            events.append(stable(f.event()))
        self.assertEqual(*events)
        mapping = {"response_body": False}
        policy = (
            {"default": mapping}
            if path == "default"
            else {"rules": [{"match": {"method": "POST"}, "set": mapping}]}
        )
        f = self.fixture(framework, policy)
        self.request(f)
        self.assertNotIn("response_body", f.event())
        if path == "default":
            policy["default"] = {"response_body": True}
        elif path == "rules":
            policy["rules"].clear()
        elif path.endswith("match"):
            policy["rules"][0]["match"]["method"] = "GET"
        else:
            mapping["response_body"] = True
        self.request(f)
        self.assertNotIn("response_body", f.event())
        self.assertEqual(len(f.events), 2)
        for bad in (False, "invalid", 1):
            malformed = (
                {path: bad}
                if path in ("default", "rules")
                else {"rules": [{path.split(".")[-1]: bad}]}
            )
            with self.subTest(invalid=bad), self.assertRaises((TypeError, ValueError)):
                LoggerConfig(policy=malformed)
        with self.assertRaises(ValueError):
            LoggerConfig(policy={"rules": [{}] * 129})
        LoggerConfig(policy={"rules": [{}] * 128})


def add_child(framework, position, key, aspect):
    def test(self):
        self.child(framework, position, key, aspect)

    test.__name__ = f"test_{framework}__{position}__{key}__{aspect}"
    path = (
        "policy.default." + key
        if position == "default"
        else "policy.rules[]." + ("match." if position == "match" else "set.") + key
    )
    test.contract = {"framework": framework, "flag": path, "aspect": aspect}
    setattr(PolicyCertification, test.__name__, test)


def add_container(framework, path):
    def test(self):
        self.container(framework, path)

    test.__name__ = (
        f"test_{framework}__container__{path.replace('.', '_').replace('[]', '')}"
    )
    test.contract = {
        "framework": framework,
        "flag": "policy." + path,
        "aspect": "behavior",
        "additional_aspects": [
            "default",
            "invalid_boundary",
            "lifetime",
            "application_invariants",
        ],
    }
    setattr(PolicyCertification, test.__name__, test)


for _framework in ("flask", "fastapi"):
    for _position, _keys in (
        ("default", sorted(BOOL_KEYS | {"mask_keys", "reason"})),
        ("set", sorted(BOOL_KEYS | {"mask_keys", "reason"})),
        ("match", sorted(SELECTORS)),
    ):
        for _key in _keys:
            for _aspect in ("default", "lifetime"):
                add_child(_framework, _position, _key, _aspect)
    for _path in ("default", "rules", "rules[].match", "rules[].set"):
        add_container(_framework, _path)
