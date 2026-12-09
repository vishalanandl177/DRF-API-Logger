"""Declarative-only rules; hard configuration limits always win."""

from collections.abc import Mapping
from types import MappingProxyType

BOOL_KEYS = frozenset(
    ("log", "headers", "request_body", "response_body", "query", "client_ip")
)
SELECTORS = frozenset(
    (
        "method",
        "methods",
        "route",
        "routes",
        "path_prefix",
        "status_code",
        "status_codes",
        "status_class",
        "status_classes",
    )
)


def _decision(value):
    if not isinstance(value, Mapping) or set(value) - (
        BOOL_KEYS | {"mask_keys", "reason"}
    ):
        raise ValueError("unknown policy decision")
    result = dict(value)
    for key, item in result.items():
        if key in BOOL_KEYS and type(item) is not bool:
            raise TypeError("policy decisions must be bool")
        if key == "mask_keys":
            if not isinstance(item, (list, tuple)) or any(
                not isinstance(k, str) for k in item
            ):
                raise TypeError("mask_keys must be strings")
            result[key] = tuple(item)
        if key == "reason" and (not isinstance(item, str) or len(item) > 256):
            raise ValueError("reason must be a short string")
    result.setdefault("mask_keys", ())
    return MappingProxyType(result)


def compile_policy(policy):
    if policy is None:
        policy = {}
    if not isinstance(policy, Mapping) or set(policy) - {"default", "rules"}:
        raise ValueError(
            "policy accepts only default and rules; callbacks are unsupported"
        )
    rules = []
    source = policy.get("rules", ())
    if not isinstance(source, (tuple, list)) or len(source) > 128:
        raise ValueError("policy rules must be a sequence of at most 128 rules")
    for rule in source:
        if (
            isinstance(rule, tuple)
            and len(rule) == 2
            and all(isinstance(item, Mapping) for item in rule)
        ):
            # dataclasses.replace() can supply our already compiled immutable rules.
            rule = {"match": rule[0], "set": rule[1]}
        if not isinstance(rule, Mapping) or set(rule) - {"match", "set"}:
            raise ValueError("each rule accepts match and set")
        match = rule.get("match", {})
        if not isinstance(match, Mapping) or set(match) - SELECTORS:
            raise ValueError("unknown policy selector")
        copied = {}
        for key, value in match.items():
            values = value if isinstance(value, (list, tuple)) else (value,)
            if len(values) > 128:
                raise ValueError("too many selector values")
            if key in ("status_code", "status_codes"):
                valid = all(type(v) is int and 100 <= v <= 599 for v in values)
            else:
                valid = all(isinstance(v, str) and 0 < len(v) <= 256 for v in values)
            if not valid:
                raise ValueError("invalid policy selector value")
            copied[key] = tuple(values)
        rules.append((MappingProxyType(copied), _decision(rule.get("set", {}))))
    # Already compiled configs can be reused without exposing mutable mappings.
    return MappingProxyType(
        {"default": _decision(policy.get("default", {})), "rules": tuple(rules)}
    )


def evaluate(policy, method, route, path, status):
    if not policy["rules"]:
        return policy["default"]
    decision = dict(policy["default"])
    masks = list(decision.get("mask_keys", ()))
    values = {
        "method": method,
        "route": route,
        "status_code": status,
        "status_class": str(status // 100) + "xx" if status is not None else None,
    }
    for match, result in policy["rules"]:
        if all(
            (
                any(path.startswith(prefix) for prefix in wanted)
                if key == "path_prefix"
                else values[
                    {
                        "methods": "method",
                        "routes": "route",
                        "status_codes": "status_code",
                        "status_classes": "status_class",
                    }.get(key, key)
                ]
                in wanted
            )
            for key, wanted in match.items()
        ):
            decision.update(result)
            masks.extend(result.get("mask_keys", ()))
    decision["mask_keys"] = tuple(masks)
    return decision
