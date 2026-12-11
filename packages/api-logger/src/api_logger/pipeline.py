import random
import re
import time
import uuid
from datetime import datetime, timezone

from .capture import DISABLED, Buffer, Retained
from .events import MetadataSnapshot
from .masking import key_forms
from .policy import evaluate
from .processing import first_header, masked_headers, query

_IDENTIFIER = re.compile(r"[A-Za-z0-9._:-]+")
_TRACEPARENT = re.compile(r"([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")


def selected(config, method, path):
    if not config.enabled or config.methods and method not in config.methods:
        return False
    if (
        path in config.exclude_paths
        or config.exclude_path_prefixes
        and any(path.startswith(p) for p in config.exclude_path_prefixes)
    ):
        return False
    return (
        config.sample_rate == 1
        or config.sample_rate > 0
        and random.random() < config.sample_rate
    )


def correlation(headers, config):
    result = {}
    if not config.enable_correlation:
        return result
    if headers:
        for header in config._safe_request_id_headers:
            value = first_header(headers, header)
            if len(value) <= config.max_metadata_chars and _IDENTIFIER.fullmatch(value):
                result["request_id"] = value
                break
    if (
        "request_id" not in result
        and config.generate_request_id
        and config.max_metadata_chars >= 32
    ):
        try:
            result["request_id"] = uuid.uuid4().hex
        except OSError:
            pass  # An unavailable system random source only omits this ID.
    if not headers:
        return result
    for header in config._safe_trace_id_headers:
        value = first_header(headers, header)
        if header.lower() == "traceparent":
            match = _TRACEPARENT.fullmatch(value)
            if (
                match
                and config.max_metadata_chars >= 32
                and match[1] != "ff"
                and int(match[2], 16)
                and int(match[3], 16)
            ):
                result["trace_id"] = match[2]
                break
        elif len(value) <= config.max_metadata_chars and _IDENTIFIER.fullmatch(value):
            result["trace_id"] = value
            break
    return result


class RequestState:
    def __init__(
        self,
        runtime,
        framework,
        method,
        path,
        headers,
        raw_query=b"",
        client=None,
        log=True,
    ):
        self.runtime, self.config = runtime, runtime.config
        self.framework, self.method, self.path = framework, method, path
        self.retained = []
        self.request_headers = (
            self._content_headers(headers) if self.config.capture_request_body else ()
        )
        self._response_headers = []
        self.request_header_capture = (
            self._retain_headers(headers)
            if log and self.config.capture_headers
            else None
        )
        self.response_header_capture = None
        self.query_capture = None
        if log and self.config.capture_query:
            self.query_capture = Retained(
                runtime,
                raw_query,
                len(raw_query),
                "query_bytes" if len(raw_query) > self.config.max_query_bytes else None,
            )
            self.retained.append(self.query_capture)
        self.client = client if self.config.capture_client_ip else None
        self.log = log
        self.ids = correlation(headers, self.config)
        self.started = time.perf_counter()
        self.response_started = None
        self.status_code = None
        self.route = None
        self.done = False
        self.request = (
            Buffer(runtime, self.config.max_request_body_bytes, True)
            if log and self.config.capture_request_body
            else DISABLED
        )
        self.response = (
            Buffer(runtime, self.config.max_response_body_bytes, True)
            if log and self.config.capture_response_body
            else DISABLED
        )

    def _content_headers(self, headers):
        return [
            (key, value if len(value) <= self.config.max_metadata_chars else "unknown")
            for key, value in headers
            if key.lower() in ("content-type", "content-encoding")
        ]

    def _retain_headers(self, headers):
        retained = Retained(
            self.runtime, headers, sum(len(key) + len(value) for key, value in headers)
        )
        self.retained.append(retained)
        return retained

    @property
    def response_headers(self):
        return self._response_headers

    @response_headers.setter
    def response_headers(self, headers):
        if self.response_header_capture is not None:
            self.response_header_capture.release()
            self.retained.remove(self.response_header_capture)
        self._response_headers = self._content_headers(headers)
        self.response_header_capture = (
            self._retain_headers(headers)
            if self.log and self.config.capture_headers
            else None
        )

    def finish(self, outcome="complete"):
        if self.done:
            return
        self.done = True
        runtime, config = self.runtime, self.config
        ticket = None
        permit = False
        try:
            if (
                not self.log
                or config.status_codes
                and self.status_code not in config.status_codes
            ):
                return
            decision = evaluate(
                config.policy, self.method, self.route, self.path, self.status_code
            )
            if not decision.get("log", True):
                return
            ticket = runtime.reserve()
            if ticket is None:
                return
            now = time.perf_counter()
            optional = (
                config.capture_headers
                or config.capture_query
                or config.capture_request_body
                or config.capture_response_body
            )
            if not optional:
                snapshot = MetadataSnapshot(
                    datetime.now(timezone.utc),
                    self.framework,
                    self.method[: config.max_metadata_chars],
                    self.route[: config.max_metadata_chars] if self.route else None,
                    self.status_code,
                    outcome,
                    now - self.started,
                    None
                    if self.response_started is None
                    else self.response_started - self.started,
                    self.ids.get("request_id"),
                    self.ids.get("trace_id"),
                    decision["reason"][: config.max_metadata_chars]
                    if "reason" in decision
                    else None,
                    self.client[: config.max_metadata_chars]
                    if config.capture_client_ip
                    and decision.get("client_ip", True)
                    and self.client
                    else None,
                )
                runtime.emit(snapshot, ticket, metadata_only=True)
                ticket = None
                return
            event = {
                "schema_version": 1,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "framework": self.framework,
                "method": self.method[: config.max_metadata_chars],
                "route": self.route[: config.max_metadata_chars]
                if self.route
                else None,
                "status_code": self.status_code,
                "outcome": outcome,
                "duration_seconds": now - self.started,
                "response_start_seconds": None
                if self.response_started is None
                else self.response_started - self.started,
                **self.ids,
            }
            if "reason" in decision:
                event["policy_reason"] = decision["reason"][: config.max_metadata_chars]
            omissions = {}
            if (
                config.capture_client_ip
                and decision.get("client_ip", True)
                and self.client
            ):
                event["client_ip"] = self.client[: config.max_metadata_chars]
            fallback = (
                dict(event, omitted={"payload": "event_size"}) if optional else None
            )
            permit = runtime.processing.acquire(blocking=False) if optional else False
            if optional and not permit:
                omissions["payload"] = "processing_busy"
            elif optional:
                keys = runtime.sensitive_keys
                if decision["mask_keys"]:
                    keys = keys.union(name for key in decision["mask_keys"] for name in key_forms(key))
                if config.capture_headers and decision.get("headers", True):
                    for name, retained in (
                        ("request_headers", self.request_header_capture),
                        ("response_headers", self.response_header_capture),
                    ):
                        items, reason = (
                            retained.claim() if retained is not None else ([], None)
                        )
                        if reason:
                            omissions[name] = reason
                        else:
                            event[name] = masked_headers(items, keys)
                if config.capture_query and decision.get("query", True):
                    raw, reason = self.query_capture.claim()
                    result, reason = (
                        (None, reason) if reason else query(raw, config, keys)
                    )
                    if reason:
                        omissions["query"] = reason
                    else:
                        event["query"] = result
                for name, buffer, headers in (
                    ("request_body", self.request, self.request_headers),
                    ("response_body", self.response, self.response_headers),
                ):
                    if not getattr(config, "capture_" + name) or not decision.get(
                        name, True
                    ):
                        continue
                    value, reason = buffer.parse(
                        first_header(headers, "content-type"),
                        first_header(headers, "content-encoding"),
                        keys,
                    )
                    if reason:
                        omissions[name] = reason
                    else:
                        event[name] = value
            if omissions:
                event["omitted"] = omissions
            runtime.emit(
                event,
                ticket,
                metadata_only=not optional or not permit,
                fallback=fallback,
            )
            ticket = None
        except Exception:  # noqa: BLE001 - logging faults must not break the response
            runtime.diagnostic("processing_error")
            if ticket is None:
                with runtime.lock:
                    runtime.counts["dropped"] += 1
        finally:
            if ticket is not None:
                runtime.discard(ticket)
            self.request.release()
            self.response.release()
            for retained in self.retained:
                retained.release()
            if permit:
                runtime.processing.release()
            self.request_headers = []
            self._response_headers = []
            self.client = None
