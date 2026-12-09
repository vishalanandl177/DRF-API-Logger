"""Bounded raw observation, with deadlines independent of application I/O."""

import json
import time

from .masking import mask


class _DisabledBuffer:
    """Immutable no-work path shared by requests with capture disabled."""

    reason = "disabled"

    def observe(self, data, complete=False):
        pass

    def omit(self, reason):
        pass

    def parse(self, content_type, encoded, keys):
        return None, "disabled"

    def release(self):
        pass


DISABLED = _DisabledBuffer()


class Retained:
    """Budget and expire optional headers/query references as well as bodies."""

    def __init__(self, runtime, value, size, reason=None):
        self.runtime, self.value, self.size = runtime, None, 0
        self.reason, self.claimed, self.deadline = reason, False, 0
        if reason is not None:
            return
        with runtime.lock:
            if runtime.state != "running":
                self.reason = "closed"
            elif runtime.capture_bytes + size > runtime.config.capture_budget_bytes:
                self.reason = "capture_budget"
            elif len(runtime.buffers) >= runtime.config.capture_max_buffers:
                self.reason = "buffer_limit"
            else:
                self.value, self.size = value, size
                runtime.capture_bytes += size
                if size:
                    runtime.buffers[id(self)] = self
                    self.deadline = (
                        time.monotonic() + runtime.config.capture_max_age_seconds
                    )

    def claim(self):
        with self.runtime.lock:
            self.claimed = True
            return self.value, self.reason

    def _clear_locked(self, reason):
        self.runtime.capture_bytes -= self.size
        self.size, self.value, self.reason = 0, None, reason
        self.runtime.buffers.pop(id(self), None)

    def release(self):
        with self.runtime.lock:
            self._clear_locked(self.reason or "released")


class Buffer:
    def __init__(self, runtime, limit, enabled):
        self.runtime, self.limit = runtime, limit
        self.data = bytearray()
        self.reason = None if enabled and limit else "disabled"
        self.complete = False
        self.claimed = False
        self.deadline = 0

    def _clear_locked(self, reason):
        self.runtime.capture_bytes -= len(self.data)
        self.data.clear()
        self.runtime.buffers.pop(id(self), None)
        self.reason = reason

    def omit(self, reason):
        with self.runtime.lock:
            self._clear_locked(reason)

    def observe(self, data, complete=False):
        if self.reason is not None:
            return
        runtime = self.runtime
        with runtime.lock:
            if self.reason is not None:
                return
            if runtime.state != "running":
                self._clear_locked("closed")
                return
            if len(self.data) + len(data) > self.limit:
                self._clear_locked("oversize")
                return
            if runtime.capture_bytes + len(data) > runtime.config.capture_budget_bytes:
                self._clear_locked("capture_budget")
                return
            if data and not self.data:
                if len(runtime.buffers) >= runtime.config.capture_max_buffers:
                    self._clear_locked("buffer_limit")
                    return
                runtime.buffers[id(self)] = self
                self.deadline = (
                    time.monotonic() + runtime.config.capture_max_age_seconds
                )
            self.data.extend(data)
            runtime.capture_bytes += len(data)
            self.complete = complete

    def parse(self, content_type, encoded, keys):
        with self.runtime.lock:
            self.claimed = True
            reason = self.reason
        if reason:
            return None, reason
        if not self.complete:
            return None, "incomplete"
        media = content_type.split(";", 1)[0].strip().lower()
        if encoded or not (
            media == "application/json"
            or media.startswith("application/")
            and media.endswith("+json")
        ):
            return None, "unsupported_content"
        try:
            parsed = json.loads(
                self.data, parse_constant=lambda _: (_ for _ in ()).throw(ValueError())
            )
            return mask(
                parsed,
                keys,
                self.runtime.config.max_json_depth,
                self.runtime.config.max_json_nodes,
            ), None
        except (ValueError, UnicodeError, RecursionError):
            return None, "invalid_json_or_structure"

    def release(self):
        with self.runtime.lock:
            self._clear_locked(self.reason or "released")
