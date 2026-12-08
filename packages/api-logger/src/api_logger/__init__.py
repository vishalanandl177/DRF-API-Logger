"""Framework-neutral HTTP logging with explicit resource and delivery bounds."""

from .config import LoggerConfig
from .context import get_context
from .events import EncodedEvent
from .sinks import CallbackSink, JsonConsoleSink, PythonLoggerSink

_INSTRUMENTATION = ("ashutdown", "get_status", "instrument", "shutdown")


def __getattr__(name):
    # Native Django imports the shared masking helper without a delivery runtime.
    if name in _INSTRUMENTATION:
        from . import instrumentation

        value = getattr(instrumentation, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()).union(_INSTRUMENTATION))


__all__ = [
    "CallbackSink",
    "EncodedEvent",
    "JsonConsoleSink",
    "LoggerConfig",
    "PythonLoggerSink",
    "ashutdown",
    "get_context",
    "get_status",
    "instrument",
    "shutdown",
]
