"""Preserve the optional WSGI response iterable length in the public wrapper."""

import unittest

from api_logger import CallbackSink, LoggerConfig
from api_logger.delivery import Runtime
from api_logger.wsgi import WSGILogger


class WSGIOutputSize(unittest.TestCase):
    def observe(self, factory):
        self.events = []
        self.runtime = Runtime(LoggerConfig(), CallbackSink(self.events.append))
        self.addCleanup(self.runtime.close)

        def app(environ, start_response):
            start_response("200 OK", [("Content-Type", "text/plain")])
            return factory()

        return WSGILogger(app, self.runtime)({"REQUEST_METHOD": "GET"}, lambda *_: None)

    def test_unsized_response_is_not_advertised_as_sized(self):
        closed = []

        def generate():
            try:
                yield b"a"
                yield b"b"
            finally:
                closed.append(True)

        result = self.observe(generate)
        try:
            self.assertEqual(next(result), b"a")
            # Waitress probes this attribute for the first response chunk
            # when the application does not set Content-Length.
            self.assertFalse(hasattr(result, "__len__"))
            self.assertEqual(list(result), [b"b"])
        finally:
            result.close()
        result.close()
        self.assertEqual(closed, [True])
        self.runtime.close()
        self.assertEqual([event["outcome"] for event in self.events], ["complete"])

    def test_sized_response_retains_length(self):
        result = self.observe(lambda: [b"only"])
        try:
            self.assertEqual(len(result), 1)
            self.assertEqual(list(result), [b"only"])
        finally:
            result.close()

    def test_sized_early_close_preserves_exception_identity(self):
        error = RuntimeError("app close")

        class Sized:
            def __iter__(self):
                return iter([b"x", b"y"])

            def __len__(self):
                return 2

            def close(self):
                raise error

        result = self.observe(Sized)
        self.assertEqual(len(result), 2)
        self.assertEqual(next(result), b"x")
        with self.assertRaises(RuntimeError) as caught:
            result.close()
        self.assertIs(caught.exception, error)
        result.close()
        self.runtime.close()
        self.assertEqual(
            [event["outcome"] for event in self.events], ["application_error"]
        )


if __name__ == "__main__":
    unittest.main()
