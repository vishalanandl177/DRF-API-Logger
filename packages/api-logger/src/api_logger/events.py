import math
from collections import namedtuple
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class EncodedEvent:
    """Immutable, already sanitized JSON; sinks need not serialize again."""

    data: bytes


class MetadataSnapshot(
    namedtuple(
        "MetadataSnapshotFields",
        "timestamp framework method route status_code outcome duration_seconds "
        "response_start_seconds request_id trace_id policy_reason client_ip",
    )
):
    """Internal immutable metadata, with a conservative retained/encoding bound."""

    __slots__ = ()

    def byte_bound(self):
        if type(self.timestamp) is not datetime:
            return None
        if self.status_code is not None and (
            type(self.status_code) is not int or not 0 <= self.status_code <= 999
        ):
            return None
        for value in (self.duration_seconds, self.response_start_seconds):
            if value is not None and (
                type(value) is not float or not math.isfinite(value)
            ):
                return None
        size = 4096
        for value in (
            self.framework,
            self.method,
            self.route,
            self.outcome,
            self.request_id,
            self.trace_id,
            self.policy_reason,
            self.client_ip,
        ):
            if value is not None:
                if type(value) is not str:
                    return None
                # Non-BMP characters can take 12 ASCII JSON bytes. Include the
                # retained Unicode and overlapping encoder/string/bytes storage,
                # plus fixed container overhead. This is a payload estimate,
                # not a whole-process heap/RSS bound.
                size += 48 * len(value)
        return size

    def to_event(self):
        event = {
            "schema_version": 1,
            "timestamp": self.timestamp.isoformat(),
            "framework": self.framework,
            "method": self.method,
            "route": self.route,
            "status_code": self.status_code,
            "outcome": self.outcome,
            "duration_seconds": self.duration_seconds,
            "response_start_seconds": self.response_start_seconds,
        }
        for key in ("request_id", "trace_id", "policy_reason", "client_ip"):
            value = getattr(self, key)
            if value is not None:
                event[key] = value
        return event
