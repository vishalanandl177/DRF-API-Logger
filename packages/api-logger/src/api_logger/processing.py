"""Bounded header and query observations; never modify application data."""

from itertools import chain, islice
from urllib.parse import parse_qsl

from .masking import FILTERED, sensitive


def headers(source, config, include=None, *, wire_names=None):
    """Replay bounded lookahead, including one-shot inner header pairs."""
    iterator = iter(source)
    reusable = isinstance(source, (list, tuple))
    replay = None if reusable else []
    observed = []
    used = 0
    for index in range(config.max_header_count):
        try:
            pair = next(iterator)
        except StopIteration:
            break
        if isinstance(pair, (list, tuple)):
            restored = pair
            parts = pair
        else:
            if reusable:
                # Earlier ordinary pairs need replay only once a one-shot pair
                # makes the original sequence unsafe to pass through unchanged.
                replay = list(source[:index])
            reusable = False
            inner = iter(pair)
            parts = tuple(islice(inner, 3))
            restored = chain(parts, inner)
        if not reusable:
            replay.append(restored)
        if len(parts) != 2:
            break
        key, value = parts
        if not isinstance(key, (str, bytes)) or not isinstance(value, (str, bytes)):
            break
        # WSGI strings are latin-1, so length is the byte length too.
        used += len(key) + len(value)
        if used > config.max_header_bytes:
            break
        if wire_names is not None and type(key) in (bytes, str):
            # Configured names are ASCII tokens. The metadata observer only
            # needs their normalized spelling and can match bytes directly.
            normalized = wire_names.get(key.lower())
            if normalized is not None:
                observed.append((normalized, value))
            continue
        key = key.decode("latin-1") if isinstance(key, bytes) else key
        if include is None or key.lower() in include:
            # Keep references to bytes. Decode optional payloads only under a
            # processing permit after aggregate capture admission.
            observed.append((key, value))
    return observed, source if reusable else chain(replay, iterator)


def first_header(items, name):
    name = name.lower()
    for key, value in items:
        if key.lower() == name:
            return value.decode("latin-1") if isinstance(value, bytes) else value
    return ""


def wsgi_headers(environ, config, include=None):
    """Observe WSGI's mapping directly; no application iterator needs replay."""
    observed = []
    value = environ.get("CONTENT_TYPE", "")
    if not isinstance(value, (str, bytes)):
        return observed
    used = 12 + len(value)
    if used > config.max_header_bytes:
        return observed
    if include is None or "content-type" in include:
        observed.append(("Content-Type", value))
    count = 1
    for key, value in environ.items():
        if not key.startswith("HTTP_"):
            continue
        if count >= config.max_header_count:
            break
        key = key[5:].replace("_", "-")
        if not isinstance(value, (str, bytes)):
            break
        count += 1
        used += len(key) + len(value)
        if used > config.max_header_bytes:
            break
        if include is None or key.lower() in include:
            observed.append((key, value))
    return observed


def masked_headers(items, keys):
    return [
        [
            key,
            FILTERED
            if sensitive(key, keys)
            else (value.decode("latin-1") if isinstance(value, bytes) else value),
        ]
        for key, value in items
    ]


def query(raw, config, keys):
    if len(raw) > config.max_query_bytes:
        return None, "query_bytes"
    if not raw:
        return [], None
    if raw.count(b"&" if isinstance(raw, bytes) else "&") + 1 > config.max_query_fields:
        return None, "query_fields"
    try:
        text = raw.decode("utf-8", "strict") if isinstance(raw, bytes) else raw
        pairs = parse_qsl(
            text, keep_blank_values=True, max_num_fields=config.max_query_fields
        )
        return [
            [key, FILTERED if sensitive(key, keys) else value] for key, value in pairs
        ], None
    except (ValueError, UnicodeError):
        return None, "invalid_query"
