"""Request observation when no payload, policy, or context work is required."""

from datetime import datetime, timezone
from time import perf_counter

from .capture import DISABLED
from .events import MetadataSnapshot
from .pipeline import correlation


class MetadataPlan:
    @classmethod
    def select(cls, runtime, framework):
        config = runtime.config
        if (
            not config.enabled
            or config.enable_logging_context
            or config.capture_headers
            or config.capture_query
            or config.capture_request_body
            or config.capture_response_body
            or config.capture_client_ip
            or config.status_codes
            or config.policy["rules"]
            or config.policy["default"] != {"mask_keys": ()}
            or any(
                type(name) is not str
                for name in config._safe_request_id_headers + config._safe_trace_id_headers
            )
        ):
            return None
        return cls(runtime, framework)

    def __init__(self, runtime, framework):
        config = self.config = runtime.config
        self.runtime, self.framework = runtime, framework
        self.publish = getattr(runtime, "publish_metadata", None)
        self.names = runtime.request_header_names
        self.always_selected = (
            config.sample_rate == 1
            and not config.methods
            and not config.exclude_paths
            and not config.exclude_path_prefixes
        )
        # Map wire names to the same normalized strings as processing.headers.
        self.asgi_names = {}
        for name in self.names:
            self.asgi_names[name] = self.asgi_names[name.encode("ascii")] = name

    def state(self, method, observed):
        return MetadataState(self, method, correlation(observed, self.config))


class MetadataState:
    __slots__ = (
        "config",
        "done",
        "ids",
        "method",
        "plan",
        "response_started",
        "route",
        "runtime",
        "started",
        "status_code",
    )
    request = response = DISABLED

    def __init__(self, plan, method, ids):
        self.plan, self.runtime, self.config = plan, plan.runtime, plan.config
        self.method, self.ids = method, ids
        self.started = perf_counter()
        self.status_code = self.response_started = self.route = None
        self.done = False

    def _fields(self, outcome):
        limit = self.config.max_metadata_chars
        return (
            self.plan.framework,
            self.method[:limit],
            self.route[:limit] if self.route else None,
            self.status_code,
            outcome,
            self.started,
            self.response_started,
            self.ids.get("request_id"),
            self.ids.get("trace_id"),
            None,
            None,
        )

    def finish(self, outcome="complete"):
        if self.done:
            return
        self.done = True
        runtime = self.runtime
        ticket = None
        try:
            fields = None
            if (
                self.plan.publish is not None
                and type(self.method) is str
                and (self.route is None or type(self.route) is str)
            ):
                fields = self._fields(outcome)
                if self.plan.publish(*fields):
                    return
            ticket = runtime.reserve()
            if ticket is None:
                return
            now = perf_counter()
            if fields is None:
                fields = self._fields(outcome)
            (
                framework,
                method,
                route,
                status,
                outcome,
                started,
                first,
                request_id,
                trace_id,
                reason,
                client,
            ) = fields
            snapshot = MetadataSnapshot(
                datetime.now(timezone.utc),
                framework,
                method,
                route,
                status,
                outcome,
                now - started,
                first - started if first is not None else None,
                request_id,
                trace_id,
                reason,
                client,
            )
            runtime.emit(snapshot, ticket, metadata_only=True)
            ticket = None
        except Exception:  # noqa: BLE001 - never replace an application result with a logging error
            runtime.diagnostic("processing_error")
            if ticket is None:
                with runtime.lock:
                    runtime.counts["dropped"] += 1
        finally:
            if ticket is not None:
                runtime.discard(ticket)
