"""Each native policy key is checked through a persistent WSGI/ASGI handler."""

from django.test import SimpleTestCase

from drf_api_logger.policy import MATCH_RULE_KEYS, LoggingPolicyDecision
from tests.contract_fixtures import NativeFixture, stable


class NativePolicyCertification(SimpleTestCase):
    databases = frozenset({"default"})

    def decision(self, protocol, position, key):
        mapping = {}
        policy = {"default": mapping} if position == "default" else {"rules": [mapping]}
        f = NativeFixture(
            self,
            protocol,
            {"DRF_API_LOGGER_DATABASE": True, "DRF_API_LOGGER_POLICY": policy},
        )
        before, _ = f.request()
        mapping[key] = getattr(LoggingPolicyDecision(), key)
        explicit, _ = f.request()
        self.assertEqual(stable(before[0]), stable(explicit[0]))
        changed = (
            ["account"]
            if key == "mask_keys"
            else "changed"
            if key == "reason"
            else key == "policy_error"
        )
        mapping[key] = changed
        events, queued = f.request()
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
                self.assertEqual(event["policy"][key], changed)
        mapping[key] = None if key == "reason" else "invalid"
        invalid, _ = f.request()
        self.assertEqual(stable(invalid[0]), stable(before[0]))

    def selector(self, protocol, key):
        canonical = {
            alias: name
            for name, aliases in MATCH_RULE_KEYS.items()
            for alias in aliases
        }.get(key, key)
        good = {
            "method": "POST",
            "route": "nested/echo/",
            "url_name": "echo",
            "namespace": "contract",
            "app_name": "contract",
            "view_name": "tests.flag_urls.Echo",
            "status_code": 201,
            "status_class": "2xx",
            "path_prefix": "/nested/",
        }[canonical]
        plural = key in {aliases[1] for aliases in MATCH_RULE_KEYS.values()}
        rule = {"response_body": False}
        f = NativeFixture(self, protocol, {"DRF_API_LOGGER_POLICY": {"rules": [rule]}})
        default, _ = f.request()
        rule[key] = [good] if plural else good
        explicit, _ = f.request()
        self.assertEqual(stable(default[0]), stable(explicit[0]))
        self.assertFalse(explicit[0]["response"])
        rule[key] = (
            [404 if canonical == "status_code" else "unrelated"]
            if plural
            else 404
            if canonical == "status_code"
            else "unrelated"
        )
        unmatched, _ = f.request()
        self.assertEqual(unmatched[0]["response"], {"account": "visible"})
        rule[key] = object()
        invalid, _ = f.request()
        self.assertEqual(invalid[0]["response"], {"account": "visible"})

    def container(self, protocol, key):
        policy = {}
        f = NativeFixture(self, protocol, {"DRF_API_LOGGER_POLICY": policy})
        before, _ = f.request()
        policy[key] = {} if key == "default" else []
        explicit, _ = f.request()
        # Configuring an empty policy container intentionally adds policy metadata.
        explicit_event = stable(explicit[0])
        explicit_event.pop("policy", None)
        self.assertEqual(stable(before[0]), explicit_event)
        policy[key] = (
            {"response_body": False} if key == "default" else [{"response_body": False}]
        )
        changed, _ = f.request()
        self.assertFalse(changed[0]["response"])
        policy[key] = None
        invalid, _ = f.request()
        self.assertEqual(invalid[0]["response"], {"account": "visible"})


def add_case(protocol, position, key):
    def test(self):
        getattr(
            self,
            "selector"
            if position == "match"
            else "container"
            if position == "container"
            else "decision",
        )(protocol, key) if position in ("match", "container") else self.decision(
            protocol, position, key
        )

    test.__name__ = f"test_{protocol}__{position}__{key}"
    path = "DRF_API_LOGGER_POLICY." + (
        key
        if position == "container"
        else ("default." if position == "default" else "rules[].") + key
    )
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": path,
        "aspect": "default",
        "additional_aspects": [
            "behavior",
            "invalid_boundary",
            "lifetime",
            "application_invariants",
        ],
    }
    setattr(NativePolicyCertification, test.__name__, test)


for _protocol in ("wsgi", "asgi"):
    for _position in ("default", "rule"):
        for _key in LoggingPolicyDecision.__dataclass_fields__:
            add_case(_protocol, _position, _key)
    for _key in [alias for aliases in MATCH_RULE_KEYS.values() for alias in aliases] + [
        "path_prefix"
    ]:
        add_case(_protocol, "match", _key)
    for _key in ("default", "rules"):
        add_case(_protocol, "container", _key)
