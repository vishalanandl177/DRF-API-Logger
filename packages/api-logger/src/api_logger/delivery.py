"""Bounded delivery, ownership, recovery and capture accounting."""

# Fault containment is deliberate: report fixed counters, never exception text.
# ruff: noqa: BLE001, S110

import inspect
import json
import os
import random
import threading
import time
from collections import Counter, deque
from contextlib import contextmanager
from datetime import datetime, timezone
from time import perf_counter

from . import coordinator
from .events import EncodedEvent, MetadataSnapshot
from .masking import DEFAULT_KEYS, key_forms

_METADATA_ENCODER = json.JSONEncoder(
    ensure_ascii=True, allow_nan=False, separators=(",", ":")
).encode


class Runtime:
    def __init__(self, config, sink):
        self.config, self.sink = config, sink
        self.sensitive_keys = frozenset(
            name for key in DEFAULT_KEYS + config.sensitive_keys for name in key_forms(key)
        )
        request_headers = (
            config._safe_request_id_headers + config._safe_trace_id_headers
            if config.enable_correlation
            else ()
        )
        if config.capture_request_body:
            request_headers += ("content-type", "content-encoding")
        self.request_header_names = (
            None
            if config.capture_headers
            else frozenset(k.lower() for k in request_headers)
        )
        self.response_header_names = (
            None
            if config.capture_headers
            else frozenset(
                ("content-type", "content-encoding")
                if config.capture_response_body
                else ()
            )
        )
        self.needs_maintenance = (
            config.recovery_enabled
            or config.capture_request_body
            or config.capture_response_body
            or config.capture_headers
            or config.capture_query
        )
        self.pid = os.getpid()
        self._initialize()

    def _initialize(self):
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.processing = threading.BoundedSemaphore(self.config.processing_concurrency)
        self.state = "created"
        self.generation = 0
        self.worker = None
        self.queue = deque()
        self.tickets = {}
        self.pending_bytes = 0
        self.capture_bytes = 0
        self.buffers = {}
        self.counts = Counter()
        self.diagnostics = Counter()
        self.circuit = "healthy"
        self.retry_at = 0
        self._startup_retry_at = None
        self.failures = 0
        self.restarts = deque()
        self.owners = set()
        self.inflight = None
        self.waiting = False
        self.sink_started = None
        self.last_success = None
        self.close_deadline = None
        self._lifespan_restart_requested = False

    def _check_pid(self):
        # Must happen before touching any lock inherited from the parent process.
        if self.pid != os.getpid():
            self.pid = os.getpid()
            self._initialize()

    @contextmanager
    def lifespan_owner(self):
        """Protect an in-progress startup without starting delivery during a probe."""
        self._check_pid()
        owner = object()
        with self.lock:
            self.owners.add(owner)
        try:
            yield owner
        finally:
            with self.lock:
                self.owners.discard(owner)

    def start(self, owner=None):
        self._check_pid()
        if not self.config.enabled:
            return
        if self.state == "running" and owner is None:
            if ((retry_at := coordinator.retry_at) is not None
                    and self.needs_maintenance and time.monotonic() >= retry_at):
                self._register_maintenance()
            return
        with self.lock:
            if owner is not None:
                self.owners.add(owner)
                if self.state in ("closing", "closed"):
                    self._lifespan_restart_requested = True
            if self.state == "closed" and self._lifespan_restart_requested:
                # A timed-out shutdown may still own the sink. A later HTTP
                # request can finish restarting once that worker actually exits.
                if self.worker is not None and self.worker.is_alive():
                    return
                self._lifespan_restart_requested = False
                self.close_deadline = None
                self._startup_retry_at = None
                self.failures = 0
                self.retry_at = 0
                self.restarts.clear()
                self.circuit = "healthy"
                self.state = "created"
            if self.state in ("closed", "closing", "failed"):
                return
            if self.state == "created":
                self.state = "running"
                try:
                    self._start_worker_locked()
                except Exception:
                    self.diagnostics["worker_start_error"] += 1
                    if self.config.recovery_enabled:
                        self._startup_retry_at = (
                            time.monotonic()
                            + self.config.recovery_initial_backoff_seconds
                        )
        if self.needs_maintenance:
            self._register_maintenance()

    def _register_maintenance(self):
        with self.lock:
            if self.state != "running":
                return
            try:
                coordinator.register(self)
            except Exception:
                self.diagnostics["coordinator_start_error"] += 1

    def _start_worker_locked(self):
        self.worker = threading.Thread(
            target=self._worker_entry,
            args=(self.generation,),
            name="api-logger-delivery",
            daemon=True,
        )
        self.worker.start()

    def _worker_entry(self, generation):
        pid = self.pid
        try:
            self._run(generation)
        except BaseException:
            # Thread exception reporting may contain sink or event data.
            pass
        if os.getpid() == pid:
            with self.lock:
                if self.state == "running" and self.generation == generation:
                    self.diagnostics["worker_exited"] += 1
                    if self.config.recovery_enabled:
                        # Wake the existing request-driven election if the
                        # coordinator is also unavailable. It owns restart limits.
                        self._startup_retry_at = 0

    def diagnostic(self, kind):
        # Only fixed internal categories are accepted. Never retain exception text.
        with self.lock:
            self.diagnostics[kind] += 1

    def reserve(self):
        self._check_pid()
        if self.state == "created":
            self.start()
        elif (startup_retry_at := self._startup_retry_at) is not None:
            # When neither thread is available, the next request can elect
            # a worker under the same backoff and restart budget as maintenance.
            now = time.monotonic()
            if now >= startup_retry_at and self.maintain(now):
                self._register_maintenance()
        with self.lock:
            cfg = self.config
            if self.state != "running" or not cfg.enabled:
                self.counts["dropped"] += 1
                return None
            if self.circuit == "half-open" or (
                self.circuit == "open"
                and (not cfg.recovery_enabled or time.monotonic() < self.retry_at)
            ):
                self.counts["dropped"] += 1
                return None
            if self.circuit == "open" and (
                self.worker is None or not self.worker.is_alive()
            ):
                self.counts["dropped"] += 1
                return None
            if self._full_locked():
                self.counts["dropped"] += 1
                return None
            return self._new_ticket_locked(cfg.max_event_bytes, self.circuit == "open")

    def _new_ticket_locked(self, charge, probe):
        try:
            ticket = object()
            pending = self.pending_bytes + charge
            self.tickets[ticket] = [charge, probe, self.generation]
        except MemoryError:
            self.counts["dropped"] += 1
            self.diagnostics["enqueue_error"] += 1
            return None
        self.pending_bytes = pending
        if probe:
            self.circuit = "half-open"
        return ticket

    def _full_locked(self):
        cfg = self.config
        return (
            len(self.tickets) >= cfg.queue_capacity
            or self.pending_bytes + cfg.max_event_bytes > cfg.queue_max_bytes
        )

    def _release_locked(self, ticket):
        entry = self.tickets.pop(ticket, None)
        if entry:
            self.pending_bytes -= entry[0]
            if entry[1] and self.circuit == "half-open":
                self.circuit = "open"

    def discard(self, ticket):
        with self.lock:
            if ticket in self.tickets:
                self.counts["dropped"] += 1
                self._release_locked(ticket)

    def emit(self, event, ticket=None, *, metadata_only=False, fallback=None):
        ticket = self.reserve() if ticket is None else ticket
        if ticket is None:
            return False
        try:
            if isinstance(event, MetadataSnapshot):
                bound = event.byte_bound()
                if bound is not None and bound <= self.config.max_event_bytes:
                    return self._publish(ticket, event, bound)
                event = event.to_event()
            # Incremental encoding also bounds allocation for an oversized event.
            if metadata_only:
                # Internal metadata has a fixed field count and bounded strings.
                # Use the C encoder without a Python iteration per scalar.
                data = _METADATA_ENCODER(event).encode("ascii")
            else:
                data = bytearray()
                for chunk in json.JSONEncoder(
                    ensure_ascii=True, allow_nan=False, separators=(",", ":")
                ).iterencode(event):
                    if len(data) + len(chunk) > self.config.max_event_bytes:
                        raise ValueError("event too large")
                    data.extend(chunk.encode("ascii"))
            if len(data) > self.config.max_event_bytes:
                raise ValueError("event too large")
            encoded = EncodedEvent(bytes(data))
        except Exception:
            if fallback is not None:
                return self.emit(fallback, ticket, metadata_only=True)
            else:
                self.discard(ticket)
                self.diagnostic("encoding_error")
                return False
        return self._publish(ticket, encoded, len(encoded.data))

    def publish_metadata(
        self,
        framework,
        method,
        route,
        status,
        outcome,
        started,
        response_started,
        request_id,
        trace_id,
        reason=None,
        client=None,
    ):
        """Try to publish sanitized completion fields in one critical section.

        True means published or counted as a capacity drop. False delegates
        lifecycle transitions and immediate size validation to reserve()/emit().
        """
        if (
            self.pid != os.getpid()
            or self.state != "running"
            or self._startup_retry_at is not None
        ):
            return False
        if type(started) is not float or (
            response_started is not None and type(response_started) is not float
        ):
            return False
        with self.lock:
            if self.state != "running" or self.circuit != "healthy":
                return False
            if self._full_locked():
                self.counts["dropped"] += 1
                return True
            # Capacity already covers a max-sized event. Build only the fixed
            # immutable snapshot here. Its bound inspects builtin scalar types
            # and lengths; serialization and all sink code stay off this lock.
            now = perf_counter()
            snapshot = MetadataSnapshot(
                datetime.now(timezone.utc),
                framework,
                method,
                route,
                status,
                outcome,
                now - started,
                None if response_started is None else response_started - started,
                request_id,
                trace_id,
                reason,
                client,
            )
            charge = snapshot.byte_bound()
            if charge is None or charge > self.config.max_event_bytes:
                return False
            ticket = self._new_ticket_locked(charge, False)
            if ticket is not None:
                self._enqueue_locked(ticket, snapshot, charge)
            # Both an accepted event and a counted admission failure are final.
            return True

    def _publish(self, ticket, encoded, retained_bytes):
        with self.lock:
            entry = self.tickets.get(ticket)
            if self.state != "running" or entry is None or entry[2] != self.generation:
                if entry:
                    self.counts["unflushed"] += 1
                    self._release_locked(ticket)
                return False
            if self.circuit != "healthy" and not entry[1]:
                self.counts["dropped"] += 1
                self._release_locked(ticket)
                return False
            return self._enqueue_locked(ticket, encoded, retained_bytes)

    def _enqueue_locked(self, ticket, encoded, retained_bytes):
        entry = self.tickets[ticket]
        accepted = self.counts["accepted"]
        try:
            pending = self.pending_bytes - entry[0] + retained_bytes
            self.counts["accepted"] = accepted + 1
            self.queue.append((ticket, encoded))
        except Exception:
            self.counts["accepted"] = accepted
            self._release_locked(ticket)
            self.counts["dropped"] += 1
            self.diagnostics["enqueue_error"] += 1
            return False
        self.pending_bytes = pending
        entry[0] = retained_bytes
        # The idle 5ms poll coalesces wakeups. A full batch or probe wakes early.
        if self.waiting and (
            entry[1] or len(self.queue) == min(32, self.config.queue_capacity)
        ):
            try:
                self.wake.set()
            except Exception:
                # The worker still owns the queue entry and polls within 5ms.
                self.diagnostics["wake_error"] += 1
        return True

    def _run(self, generation):
        worker_pid = self.pid
        next_heartbeat = time.monotonic() + 0.1
        previous = None
        while True:
            # A sink can fork from its worker. Only the original process may
            # reconcile this delivery or acquire the next queue lock.
            if os.getpid() != worker_pid:
                return
            now = time.monotonic()
            with self.lock:
                # Reconcile the previous delivery and claim the next event in
                # one critical section. Tickets include the worker-held event.
                if previous is not None:
                    ticket, success, exited = previous
                    self.counts["delivered" if success else "failed"] += 1
                    if success:
                        self.last_success = now
                        self.failures = 0
                        self.circuit = "healthy"
                    else:
                        self.failures += 1
                        delay = min(
                            self.config.recovery_max_backoff_seconds,
                            self.config.recovery_initial_backoff_seconds
                            * 2 ** min(self.failures - 1, 30),
                        )
                        self.retry_at = now + delay * random.uniform(0.8, 1)
                        self.circuit = "open"
                        while self.queue:
                            pending = self.queue.popleft()[0]
                            self.counts["dropped"] += 1
                            self._release_locked(pending)
                    self._release_locked(ticket)
                    self.inflight = None
                    self.sink_started = None
                    previous = None
                    if exited:
                        return
                if generation != self.generation and not self.queue:
                    break
                if self.queue:
                    self.waiting = False
                    ticket, event = self.queue.popleft()
                    self.inflight = ticket
                    self.sink_started = (
                        None if isinstance(event, MetadataSnapshot) else now
                    )
                elif self.state != "running":
                    break
                else:
                    ticket = None
                    self.waiting = True
                    self.wake.clear()
            if self.needs_maintenance and now >= next_heartbeat:
                try:
                    coordinator.ensure_alive()
                except Exception:
                    self.diagnostic("coordinator_start_error")
                next_heartbeat = now + 0.1
            if ticket is None:
                self.wake.wait(0.005)
                continue
            success = False
            exited = False
            try:
                if isinstance(event, MetadataSnapshot):
                    try:
                        event = EncodedEvent(
                            _METADATA_ENCODER(event.to_event()).encode("ascii")
                        )
                        if len(event.data) > self.config.max_event_bytes:
                            raise ValueError("event too large")
                    except Exception:
                        event = None
                    if os.getpid() != worker_pid:
                        return
                    if event is None:
                        with self.lock:
                            self.counts["dropped"] += 1
                            self.diagnostics["encoding_error"] += 1
                            self._release_locked(ticket)
                            self.inflight = self.sink_started = None
                        ticket = None
                        continue
                    with self.lock:
                        entry = self.tickets[ticket]
                        self.pending_bytes -= entry[0] - len(event.data)
                        entry[0] = len(event.data)
                        self.sink_started = time.monotonic()
                result = self.sink.emit(event)
                try:
                    if result is not None and inspect.isawaitable(result):
                        if inspect.iscoroutine(result):
                            result.close()
                        raise TypeError("async output sinks are unsupported")
                finally:
                    del result
                success = True
            except Exception:
                pass
            except BaseException:
                # A callback can terminate its worker. Do not let threading's
                # default exception reporter disclose its message or payload.
                exited = True
            finally:
                # BaseException still reconciles its owned ticket before exit.
                previous = (ticket, success, exited) if ticket is not None else None
                del event
        if self.close_deadline is not None:
            try:
                flush = getattr(self.sink, "flush", None)
                if os.getpid() == worker_pid and callable(flush):
                    flush(max(0, self.close_deadline - time.monotonic()))
            except BaseException:
                if os.getpid() == worker_pid:
                    self.diagnostic("flush_error")

    def maintain(self, now):
        with self.lock:
            for buffer in list(self.buffers.values()):
                if not buffer.claimed and now >= buffer.deadline:
                    buffer._clear_locked("expired")
            if self.state != "running" or not self.config.recovery_enabled:
                return
            while (
                self.restarts
                and now - self.restarts[0] >= self.config.worker_restart_window_seconds
            ):
                self.restarts.popleft()
            if self.worker is None or not self.worker.is_alive():
                if self.inflight is not None:
                    self.counts["failed"] += 1
                    self._release_locked(self.inflight)
                    self.inflight = None
                    self.sink_started = None
                if len(self.restarts) >= self.config.worker_restart_limit:
                    if self._startup_retry_at is not None:
                        self._startup_retry_at = (
                            self.restarts[0] + self.config.worker_restart_window_seconds
                        )
                    return
                if self._startup_retry_at is not None and now < self._startup_retry_at:
                    return
                self.restarts.append(now)
                self.counts["worker_restarts"] += 1
                if self.circuit == "healthy":
                    self.circuit = "open"
                self.retry_at = max(self.retry_at, now)
                try:
                    self._start_worker_locked()
                except Exception:
                    self.diagnostics["worker_start_error"] += 1
                    self._startup_retry_at = (
                        now + self.config.recovery_initial_backoff_seconds
                    )
                else:
                    self._startup_retry_at = None
                    return True

    def close(self, owner=None):
        self._check_pid()
        with self.lock:
            if owner is not None:
                self.owners.discard(owner)
                if self.owners:
                    return
            self._lifespan_restart_requested = False
            if self.state in ("closing", "closed"):
                return
            self.state = "closing"
            self.close_deadline = time.monotonic() + self.config.flush_timeout_seconds
            self.generation += 1
            self.wake.set()
            worker = self.worker
        coordinator.unregister(self)
        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join(self.config.flush_timeout_seconds)
        with self.lock:
            while self.queue:
                ticket, _ = self.queue.popleft()
                self.counts["unflushed"] += 1
                self._release_locked(ticket)
            # Encoding reservations may race with close, but cannot publish afterward.
            for ticket in list(self.tickets):
                if ticket is not self.inflight:
                    self.counts["unflushed"] += 1
                    self._release_locked(ticket)
            if self.inflight:
                self.counts["unflushed"] += 1
            for buffer in list(self.buffers.values()):
                if not buffer.claimed:
                    buffer._clear_locked("closed")
            self.state = "closed"

    def status(self):
        self._check_pid()
        with self.lock:
            result = {
                key: self.counts[key]
                for key in (
                    "accepted",
                    "delivered",
                    "failed",
                    "dropped",
                    "unflushed",
                    "worker_restarts",
                )
            }
            result.update(
                state=self.state,
                pending_count=len(self.tickets),
                pending_bytes=self.pending_bytes,
                capture_bytes=self.capture_bytes,
                capture_buffers=len(self.buffers),
                circuit=self.circuit,
                worker_alive=bool(self.worker and self.worker.is_alive()),
                sink_stalled=self.sink_started is not None
                and time.monotonic() - self.sink_started
                >= self.config.sink_stall_seconds,
                last_success=self.last_success,
                diagnostics=dict(self.diagnostics),
                pid=self.pid,
            )
            result["recovery_exhausted"] = (
                len(self.restarts) >= self.config.worker_restart_limit
                and not result["worker_alive"]
            )
        result.update(coordinator.status())
        return result
