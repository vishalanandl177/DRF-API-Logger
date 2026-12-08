"""Application setup facade. No import-time workers or global logging changes."""

import inspect
import os
import threading
import weakref

from .config import LoggerConfig
from .delivery import Runtime
from .discovery import discover
from .sinks import JsonConsoleSink

_bindings = weakref.WeakValueDictionary()
_lock = threading.Lock()
_pid = os.getpid()


def _process_lock():
    global _pid, _lock
    if _pid != os.getpid():
        _pid = os.getpid()
        _lock = threading.Lock()
    return _lock


def _routes(app):
    result = {}

    def add(key, value):
        if key in result and result[key] != value:
            result[key] = None
        else:
            result[key] = value

    def visit(routes, prefix=""):
        for route in routes:
            template = getattr(route, "path", None)
            if not isinstance(template, str):
                continue
            template = prefix + template
            endpoint = getattr(route, "endpoint", None)
            add(id(route), template)
            if endpoint is not None:
                add(id(endpoint), template)
            children = getattr(route, "routes", ())
            if children:
                visit(children, template.rstrip("/"))

    visit(app.routes)
    return result


def instrument(app, *, framework="auto", protocol=None, config=None, sink=None):
    if framework not in (
        "auto",
        "fastapi",
        "starlette",
        "flask",
        "django",
        "asgi",
        "wsgi",
    ):
        raise ValueError("unsupported framework")
    if protocol not in (None, "asgi", "wsgi"):
        raise ValueError("protocol must be asgi or wsgi")
    if config is not None and not isinstance(config, LoggerConfig):
        raise TypeError(
            "config must be LoggerConfig; framework flags are not universal options"
        )
    effective = config or LoggerConfig()
    with _process_lock():
        wrapper = _bindings.get(id(app))
        if wrapper is not None:
            if (
                wrapper.runtime.config != effective
                or wrapper._sink_argument is not sink
            ):
                raise ValueError(
                    "application already instrumented with different configuration"
                )
            if protocol is not None and protocol != wrapper._protocol:
                raise ValueError("conflicting protocol")
            if framework != "auto" and framework != wrapper.framework:
                raise ValueError("conflicting framework")
            return (
                app
                if wrapper.framework == "flask"
                or getattr(wrapper, "_passthrough_original", False)
                else wrapper
            )
        detected, detected_protocol = discover(app)
        if detected == "django":
            if framework not in ("auto", "django") or protocol not in (
                None,
                detected_protocol,
            ):
                raise ValueError("conflicting Django framework or protocol")
            if config is not None or sink is not None:
                raise ValueError("Django uses native DRF_API_LOGGER settings and sinks")
            from drf_api_logger.universal import validate_native

            return validate_native(app)
        if detected is not None:
            if framework not in ("auto", detected) or protocol not in (
                None,
                detected_protocol,
            ):
                raise ValueError("conflicting framework or protocol")
            framework, protocol = detected, detected_protocol
        else:
            if framework in ("asgi", "wsgi"):
                if protocol not in (None, framework):
                    raise ValueError("conflicting protocol")
                protocol = framework
            elif framework != "auto":
                raise ValueError(
                    "framework override does not match the application type"
                )
            if protocol is None:
                raise ValueError(
                    'unknown application; specify protocol="asgi" or "wsgi"'
                )
            framework = protocol
        if not callable(app):
            raise TypeError("app must be callable")
        selected_sink = JsonConsoleSink() if sink is None else sink
        if not callable(
            getattr(selected_sink, "emit", None)
        ) or inspect.iscoroutinefunction(selected_sink.emit):
            raise TypeError(
                "sink must expose synchronous emit(EncodedEvent); use CallbackSink for callbacks"
            )
        runtime = Runtime(effective, selected_sink)
        if protocol == "asgi":
            from .asgi import ASGILogger

            wrapper = ASGILogger(
                app, runtime, framework, _routes(app) if detected else None
            )
        else:
            from .wsgi import WSGILogger

            wrapper = WSGILogger(
                app.wsgi_app if framework == "flask" else app, runtime, framework
            )
            if framework == "flask" and effective.enabled:
                from flask import request

                @app.before_request
                def _logger_route():
                    active_request = request._get_current_object()
                    state = active_request.environ.get("api_logger.state")
                    rule = active_request.url_rule
                    if state is not None and rule is not None:
                        state.route = rule.rule

                app.wsgi_app = wrapper
                app.extensions["api_logger"] = wrapper
        wrapper._sink_argument = sink
        wrapper._protocol = protocol
        wrapper._original_app = app
        _bindings[id(app)] = wrapper
        _bindings[id(wrapper)] = wrapper
        if not effective.enabled:
            # Keep diagnostics available without adding a request-path call.
            # The application owns this cycle; the global registry holds no owner.
            try:
                app._api_logger_disabled_binding = wrapper
                wrapper._passthrough_original = True
            except (AttributeError, TypeError):
                return wrapper
            return app
        return app if framework == "flask" else wrapper


def _runtime(app):
    with _process_lock():
        wrapper = _bindings.get(id(app))
    if wrapper is None:
        raise ValueError(
            "application has not been instrumented with a universal runtime"
        )
    return wrapper.runtime


def get_status(app):
    if discover(app)[0] == "django":
        from drf_api_logger import apps

        return {
            "framework": "django",
            "native": True,
            **(
                apps.LOGGER_THREAD.get_status()
                if apps.LOGGER_THREAD
                else {"database_worker": False}
            ),
        }
    return _runtime(app).status()


def shutdown(app):
    """Bounded synchronous shutdown. Async callers should use ashutdown."""
    _runtime(app).close()


async def ashutdown(app):
    import asyncio

    await asyncio.to_thread(shutdown, app)
