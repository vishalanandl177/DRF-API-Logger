import time

from .context import current
from .metadata import MetadataPlan
from .pipeline import RequestState, selected
from .processing import headers, wsgi_headers


class Input:
    def __init__(self, stream, buffer, length):
        self.stream, self.buffer, self.length, self.total = stream, buffer, length, 0

    def _observe(self, data, eof=False):
        self.total += len(data)
        self.buffer.observe(
            data, eof or self.length is not None and self.total >= self.length
        )
        return data

    def read(self, *args):
        data = self.stream.read(*args)
        unlimited = not args or args[0] is None or args[0] < 0
        return self._observe(data, unlimited or not data and args[0] != 0)

    def readline(self, *args):
        data = self.stream.readline(*args)
        return self._observe(data, not data and (not args or args[0] != 0))

    def readlines(self, *args):
        lines = self.stream.readlines(*args)
        for line in lines:
            self._observe(line)
        if not lines or not args or args[0] <= 0:
            self._observe(b"", True)
        return lines

    def readinto(self, target):
        size = self.stream.readinto(target)
        if size is not None:
            self._observe(memoryview(target)[:size], size == 0 and len(target) > 0)
        return size

    def read1(self, *args):
        data = self.stream.read1(*args)
        return self._observe(data, not data and (not args or args[0] != 0))

    def readinto1(self, target):
        size = self.stream.readinto1(target)
        if size is not None:
            self._observe(memoryview(target)[:size], size == 0 and len(target) > 0)
        return size

    def readall(self):
        return self._observe(self.stream.readall(), True)

    def __getattribute__(self, key):
        if key in ("readinto", "read1", "readinto1", "readall"):
            # Optional methods stay absent if the underlying stream lacks them.
            getattr(object.__getattribute__(self, "stream"), key)
        return object.__getattribute__(self, key)

    def __iter__(self):
        return self

    def __next__(self):
        try:
            return self._observe(next(self.stream))
        except StopIteration:
            self._observe(b"", True)
            raise

    def __getattr__(self, key):
        return getattr(self.stream, key)


class Output:
    def __new__(cls, iterable, state):
        if cls is Output and getattr(type(iterable), "__len__", None) is not None:
            return object.__new__(_SizedOutput)
        return object.__new__(cls)

    def __init__(self, iterable, state):
        self.iterable, self.iterator, self.state = iterable, iter(iterable), state
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        token = (
            current.set(self.state.ids)
            if self.state.config.enable_logging_context
            else None
        )
        try:
            data = next(self.iterator)
            if self.state.config.capture_response_body:
                self.state.response.observe(data)
            return data
        except StopIteration:
            if self.state.config.capture_response_body:
                self.state.response.observe(b"", True)
            self.state.finish()
            raise
        except BaseException:
            self.state.finish("application_error")
            raise
        finally:
            if token is not None:
                current.reset(token)

    def close(self):
        if self.closed:
            return
        self.closed = True
        token = (
            current.set(self.state.ids)
            if self.state.config.enable_logging_context
            else None
        )
        try:
            close = getattr(self.iterable, "close", None)
            if close:
                close()
        except BaseException:
            if self.state.done:
                self.state.runtime.diagnostic("post_response_application_error")
            else:
                self.state.finish("application_error")
            raise
        finally:
            self.state.finish("closed_early")
            if token is not None:
                current.reset(token)


class _SizedOutput(Output):
    def __len__(self):
        return len(self.iterable)


class WSGILogger:
    def __init__(self, app, runtime, framework="wsgi"):
        self.app, self.runtime, self.framework = app, runtime, framework
        self.metadata = MetadataPlan.select(runtime, framework)
        self.always_selected = self.metadata is not None and self.metadata.always_selected
        self.observe_response_headers = (
            runtime.config.capture_headers or runtime.config.capture_response_body
        )

    def __call__(self, environ, start_response):
        config = self.runtime.config
        if not config.enabled:
            return self.app(environ, start_response)
        method = environ.get("REQUEST_METHOD", "")
        log = self.always_selected or selected(
            config, method, environ.get("PATH_INFO", "")
        )
        if not log and not config.enable_logging_context:
            return self.app(environ, start_response)
        if log:
            self.runtime.start()
        observed = wsgi_headers(environ, config, self.runtime.request_header_names)
        if self.metadata is not None:
            state = self.metadata.state(method, observed)
        else:
            state = RequestState(
                self.runtime,
                self.framework,
                environ.get("REQUEST_METHOD", ""),
                environ.get("PATH_INFO", ""),
                observed,
                environ.get("QUERY_STRING", ""),
                environ.get("REMOTE_ADDR"),
                log,
            )
        del observed
        environ = environ.copy()
        environ["api_logger.state"] = state
        if config.capture_request_body and log:
            try:
                length = int(environ.get("CONTENT_LENGTH", ""))
            except (ValueError, TypeError):
                length = None
            environ["wsgi.input"] = Input(environ["wsgi.input"], state.request, length)
        token = current.set(state.ids) if config.enable_logging_context else None

        def wrapped_start(status, response_headers, exc_info=None):
            observed = None
            if self.observe_response_headers:
                observed, replay = headers(
                    response_headers, config, self.runtime.response_header_names
                )
            else:
                replay = (
                    response_headers
                    if isinstance(response_headers, (list, tuple))
                    else list(response_headers)
                )
            # WSGI explicitly requires a list, unlike ASGI's iterable headers.
            write = start_response(
                status,
                response_headers if replay is response_headers else list(replay),
                exc_info,
            )
            state.status_code = int(status.split(" ", 1)[0])
            state.response_started = time.perf_counter()
            if observed is not None:
                state.response_headers = observed

            if not config.capture_response_body:
                return write

            def wrapped_write(data):
                result = write(data)
                state.response.observe(data)
                return result

            return wrapped_write

        try:
            result = self.app(environ, wrapped_start)
            wrapper = environ.get("wsgi.file_wrapper")
            if isinstance(wrapper, type) and isinstance(result, wrapper):
                state.response.omit("optimized_transfer")
                state.finish("handoff")
                return result
            return Output(result, state)
        except BaseException:
            state.finish("application_error")
            raise
        finally:
            if token is not None:
                current.reset(token)
