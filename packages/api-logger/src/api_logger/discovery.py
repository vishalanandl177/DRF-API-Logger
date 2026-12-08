"""Detect actual loaded class identities once, without importing frameworks."""

import sys


def discover(app):
    candidates = (
        ("fastapi.applications", "FastAPI", "fastapi", "asgi"),
        ("starlette.applications", "Starlette", "starlette", "asgi"),
        ("flask.app", "Flask", "flask", "wsgi"),
        ("django.core.handlers.asgi", "ASGIHandler", "django", "asgi"),
        ("django.core.handlers.wsgi", "WSGIHandler", "django", "wsgi"),
    )
    for module, name, framework, protocol in candidates:
        cls = getattr(sys.modules.get(module), name, None)
        if cls is not None and isinstance(app, cls):
            return framework, protocol
    return None, None
