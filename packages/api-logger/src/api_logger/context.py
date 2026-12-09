from contextvars import ContextVar

current = ContextVar("api_logger_context", default=None)


def get_context():
    return dict(current.get() or {})
