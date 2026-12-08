from contextvars import ContextVar


_correlation_context = ContextVar('drf_api_logger_correlation_context', default={})


def set_correlation_context(context):
    # Preserve the legacy public return value.
    push_correlation_context(context)


def push_correlation_context(context):
    if type(context) is not dict:
        context = {}
    return _correlation_context.set(context.copy())


def reset_correlation_context(token):
    _correlation_context.reset(token)


def get_correlation_context():
    return _correlation_context.get({}).copy()


def clear_correlation_context():
    _correlation_context.set({})
