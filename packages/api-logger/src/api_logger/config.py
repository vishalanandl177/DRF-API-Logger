"""Strict, immutable configuration for the new API only."""

import math
import re
from dataclasses import dataclass, fields

from .masking import DEFAULT_KEYS, key_forms, sensitive
from .policy import compile_policy


@dataclass(frozen=True)
class LoggerConfig:
    enabled: bool = True
    capture_headers: bool = False
    capture_query: bool = False
    max_query_bytes: int = 8192
    max_query_fields: int = 100
    capture_request_body: bool = False
    capture_response_body: bool = False
    capture_client_ip: bool = False
    max_request_body_bytes: int = 32768
    max_response_body_bytes: int = 65536
    sensitive_keys: tuple = ()
    sample_rate: float = 1.0
    exclude_paths: tuple = ()
    exclude_path_prefixes: tuple = ()
    methods: tuple = ()
    status_codes: tuple = ()
    enable_correlation: bool = True
    enable_logging_context: bool = False
    request_id_headers: tuple = ("X-Request-ID", "X-Correlation-ID")
    trace_id_headers: tuple = ("traceparent",)
    generate_request_id: bool = True
    policy: object = None
    max_header_count: int = 64
    max_header_bytes: int = 16384
    max_metadata_chars: int = 256
    max_json_depth: int = 32
    max_json_nodes: int = 4096
    queue_capacity: int = 1024
    queue_max_bytes: int = 8388608
    capture_budget_bytes: int = 8388608
    capture_max_age_seconds: float = 5.0
    capture_max_buffers: int = 128
    processing_concurrency: int = 2
    max_event_bytes: int = 131072
    flush_timeout_seconds: float = 2.0
    recovery_enabled: bool = True
    recovery_initial_backoff_seconds: float = 1.0
    recovery_max_backoff_seconds: float = 60.0
    worker_restart_limit: int = 3
    worker_restart_window_seconds: float = 300.0
    sink_stall_seconds: float = 5.0

    def __post_init__(self):
        zero_allowed = {"max_request_body_bytes", "max_response_body_bytes"}
        for field in fields(self):
            value, default = getattr(self, field.name), field.default
            if type(default) is bool and type(value) is not bool:
                raise TypeError(field.name + " must be bool")
            if type(default) is int and (
                type(value) is not int
                or value < (0 if field.name in zero_allowed else 1)
            ):
                raise ValueError(field.name + " has an invalid integer limit")
            if type(default) is float:
                minimum = (
                    0
                    if field.name in ("sample_rate", "flush_timeout_seconds")
                    else 0.000001
                )
                if (
                    type(value) not in (int, float)
                    or not math.isfinite(value)
                    or value < minimum
                ):
                    raise ValueError(field.name + " must be finite and within bounds")
            if type(default) is tuple:
                if not isinstance(value, (list, tuple)):
                    raise TypeError(field.name + " must be a list or tuple")
                if field.name == "status_codes":
                    valid = all(
                        type(item) is int and 100 <= item <= 599 for item in value
                    )
                else:
                    valid = all(
                        isinstance(item, str) and item and len(item) <= 256
                        for item in value
                    )
                if not valid:
                    raise ValueError(field.name + " contains an invalid value")
                object.__setattr__(self, field.name, tuple(value))
        if self.sample_rate > 1:
            raise ValueError("sample_rate must be between 0 and 1")
        if self.max_event_bytes > self.queue_max_bytes:
            raise ValueError("max_event_bytes must fit queue_max_bytes")
        if self.recovery_initial_backoff_seconds > self.recovery_max_backoff_seconds:
            raise ValueError("initial backoff exceeds maximum")
        if self.enable_logging_context and not self.enable_correlation:
            raise ValueError("logging context requires correlation")
        object.__setattr__(
            self,
            "methods",
            tuple(dict.fromkeys(method.upper() for method in self.methods)),
        )
        if any(
            not re.fullmatch(r"[A-Z!#$%&'*+.^_`|~0-9-]+", method)
            for method in self.methods
        ):
            raise ValueError("methods must be uppercase HTTP tokens")
        if any(
            not path.startswith("/")
            for path in self.exclude_paths + self.exclude_path_prefixes
        ):
            raise ValueError("excluded paths must begin with /")
        policy = compile_policy(self.policy)
        masked_keys = {name for key in DEFAULT_KEYS + self.sensitive_keys for name in key_forms(key)}
        decisions = [policy["default"], *(decision for _, decision in policy["rules"])]
        for decision in decisions:
            masked_keys.update(name for key in decision["mask_keys"] for name in key_forms(key))
        for header in self.request_id_headers + self.trace_id_headers:
            if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", header):
                raise ValueError("invalid correlation header name")
        for field_name in ("request_id_headers", "trace_id_headers"):
            safe_headers = tuple(header for header in getattr(self, field_name) if not sensitive(header, masked_keys))
            object.__setattr__(self, "_safe_" + field_name, safe_headers)
        object.__setattr__(self, "policy", policy)
