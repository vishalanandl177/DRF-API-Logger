"""Pure masking primitives shared by framework adapters."""

import math
import re

DEFAULT_KEYS = (
    "password",
    "token",
    "access",
    "refresh",
    "authorization",
    "proxy_authorization",
    "cookie",
    "set_cookie",
    "x_api_key",
    "api_key",
    "secret",
    "client_secret",
    "private_key",
    "sessionid",
    "csrfmiddlewaretoken",
)
FILTERED = "***FILTERED***"


def normalize(key):
    return str(key).strip().lower().replace("-", "_")


def key_forms(key):
    text = str(key).strip().replace("-", "_")
    yield text.lower()
    if not text.islower() and not text.isupper():
        yield re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", text).lower()


def sensitive(key, keys):
    return any(
        name in keys or any(k and name.endswith("_" + k) for k in keys)
        for name in key_forms(key)
    )


def mask(value, keys, max_depth=32, max_nodes=4096):
    remaining = max_nodes

    def visit(item, depth):
        nonlocal remaining
        remaining -= 1
        if depth > max_depth or remaining < 0:
            raise ValueError("JSON structure limit")
        if isinstance(item, dict):
            return {
                key: FILTERED if sensitive(key, keys) else visit(child, depth + 1)
                for key, child in item.items()
            }
        if isinstance(item, list):
            return [visit(child, depth + 1) for child in item]
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("non-finite JSON number")
        return item

    return visit(value, 0)
