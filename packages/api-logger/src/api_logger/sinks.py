import inspect
import json
import logging
import sys


class JsonConsoleSink:
    def emit(self, event):
        stream = sys.stdout
        if hasattr(stream, "buffer"):
            stream.buffer.write(event.data + b"\n")
            stream.buffer.flush()
        else:
            stream.write(event.data.decode("utf-8") + "\n")
            stream.flush()


class PythonLoggerSink:
    """Use an explicitly supplied logger without configuring its handlers."""

    def __init__(self, logger, level=logging.INFO):
        if not isinstance(logger, (logging.Logger, logging.LoggerAdapter)):
            raise TypeError(
                "PythonLoggerSink requires a logging Logger or LoggerAdapter"
            )
        if type(level) is not int:
            raise TypeError("level must be an integer logging level")
        self.logger, self.level = logger, level

    def emit(self, event):
        self.logger.log(self.level, event.data.decode("utf-8"))


class CallbackSink:
    """Synchronous callbacks run only on the bounded delivery worker."""

    def __init__(self, callback):
        if (
            not callable(callback)
            or inspect.iscoroutinefunction(callback)
            or inspect.iscoroutinefunction(getattr(callback, "__call__", None))  # noqa: B004 - inspect callable instances for async implementations
        ):
            raise TypeError("CallbackSink requires a synchronous callable")
        self.callback = callback

    def emit(self, event):
        result = self.callback(json.loads(event.data))
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise TypeError("async sink results are unsupported")
