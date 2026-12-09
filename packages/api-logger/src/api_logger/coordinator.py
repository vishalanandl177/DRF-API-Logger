"""One process-local maintenance thread, never an event or sink consumer."""

# Coordinator faults must not escape to applications or disclose exception text.
# ruff: noqa: BLE001
import os
import threading
import time
import weakref
from collections import deque

_pid = os.getpid()
_lock = threading.Lock()
_owners = weakref.WeakSet()
_thread = None
_generation = 0
_restarts = deque()
retry_at = None


def _reset_pid():
    global _pid, _lock, _owners, _thread, _generation, _restarts, retry_at
    if _pid != os.getpid():
        _pid = os.getpid()
        _lock = threading.Lock()
        _owners = weakref.WeakSet()
        _thread = None
        _generation = 0
        _restarts = deque()
        retry_at = None


def register(runtime):
    _reset_pid()
    with _lock:
        _owners.add(runtime)
    ensure_alive()


def unregister(runtime):
    _reset_pid()
    with _lock:
        _owners.discard(runtime)


def ensure_alive():
    global _thread, _generation, retry_at
    _reset_pid()
    with _lock:
        if not _owners or (_thread is not None and _thread.is_alive()):
            return
        now = time.monotonic()
        if retry_at is not None and now < retry_at:
            return
        while _restarts and now - _restarts[0] >= 300:
            _restarts.popleft()
        if _thread is not None:
            if len(_restarts) >= 3:
                retry_at = _restarts[0] + 300
                return
            _restarts.append(now)
        _generation += 1
        try:
            _thread = threading.Thread(
                target=_run, args=(_generation,), name="api-logger-maintenance", daemon=True
            )
            _thread.start()
        except Exception:
            retry_at = now + 1
            raise
        retry_at = None


def status():
    _reset_pid()
    with _lock:
        return {
            "coordinator_alive": bool(_thread and _thread.is_alive()),
            "coordinator_generation": _generation,
            "coordinator_restarts": len(_restarts),
        }


def _run(generation):
    global _thread, retry_at
    while True:
        try:
            with _lock:
                if generation != _generation:
                    return
                owners = list(_owners)
                if not owners:
                    # Retirement and subsequent registration share the same lock.
                    _thread = None
                    return
            now = time.monotonic()
            for runtime in owners:
                try:
                    runtime.maintain(now)
                except Exception:
                    runtime.diagnostic("maintenance_error")
            del owners
            time.sleep(0.05)
        except Exception:
            time.sleep(0.1)
        except BaseException:
            # Delivery may itself be blocked. Let the next eligible request
            # elect a coordinator under the same shared restart budget.
            with _lock:
                if generation == _generation:
                    retry_at = 0
            return
