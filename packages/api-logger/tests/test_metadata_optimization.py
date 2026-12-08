"""Metadata work stays minimal without changing protocol or encoding behavior."""

import json
import unittest
from itertools import chain
from unittest.mock import patch

from api_logger import LoggerConfig, processing
from api_logger.delivery import Runtime
from api_logger.processing import headers
from api_logger.wsgi import WSGILogger


class MetadataOptimization(unittest.TestCase):
    def test_wsgi_header_observer_matches_generic_bounds_without_replaying_environ(
        self,
    ):
        for count in (1, 2, 4, 64):
            for size in (1, 12, 20, 30, 1000):
                for include in (None, frozenset(), {"x-request-id", "content-type"}):
                    for value in ("text/plain", b"text/plain", 42):
                        config = LoggerConfig(
                            max_header_count=count, max_header_bytes=size
                        )
                        environ = {
                            "CONTENT_TYPE": value,
                            "HTTP_HOST": "example.test",
                            "HTTP_X_REQUEST_ID": "accepted",
                            "wsgi.url_scheme": "http",
                            "HTTP_X_OTHER": 42,
                        }
                        source = chain(
                            (("Content-Type", value),),
                            (
                                (key[5:].replace("_", "-"), item)
                                for key, item in environ.items()
                                if key.startswith("HTTP_")
                            ),
                        )
                        expected, _ = headers(source, config, include)
                        with self.subTest(
                            count=count, size=size, include=include, value=value
                        ):
                            self.assertEqual(
                                processing.wsgi_headers(environ, config, include),
                                expected,
                            )
                        self.assertEqual(environ["HTTP_X_REQUEST_ID"], "accepted")

    def test_metadata_replays_one_shot_response_headers_as_wsgi_list(self):
        runtime = Runtime(
            LoggerConfig(), type("Sink", (), {"emit": lambda self, event: None})()
        )
        self.addCleanup(runtime.close)
        pairs = [
            ("Content-Type", "text/plain"),
            ("Set-Cookie", "first=1"),
            ("Set-Cookie", "second=2"),
        ]
        seen = []

        def app(environ, start):
            start("200 OK", iter(pairs))
            return [b"ok"]

        def start(status, values, exc_info=None):
            self.assertIsInstance(values, list)
            seen.extend(values)

        output = WSGILogger(app, runtime)(
            {"REQUEST_METHOD": "GET", "PATH_INFO": "/"}, start
        )
        self.assertEqual(list(output), [b"ok"])
        output.close()
        self.assertEqual(seen, pairs)

    def test_wsgi_metadata_does_not_observe_response_headers(self):
        config = LoggerConfig()
        events = []

        class Sink:
            def emit(self, event):
                events.append(json.loads(event.data))

        runtime = Runtime(config, Sink())
        self.addCleanup(runtime.close)
        response_headers = [
            ("Set-Cookie", "first=secret"),
            ("Set-Cookie", "second=secret"),
        ]
        seen = []

        def app(environ, start):
            start("200 OK", response_headers)
            return [b"ok"]

        def start(status, values, exc_info=None):
            seen.append((status, values))
            return lambda data: None

        with patch("api_logger.wsgi.headers", wraps=headers) as observe:
            response = WSGILogger(app, runtime)(
                {"REQUEST_METHOD": "GET", "PATH_INFO": "/"}, start
            )
            self.assertEqual(list(response), [b"ok"])
            response.close()
            self.assertEqual(observe.call_count, 0)
        runtime.close()
        self.assertIs(seen[0][1], response_headers)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["status_code"], 200)
        self.assertNotIn("response_headers", events[0])

    def test_sequence_and_one_shot_headers_have_identical_bounded_observation(self):
        for count in (1, 2, 4):
            for size in (1, 20, 100):
                config = LoggerConfig(max_header_count=count, max_header_bytes=size)
                pairs = [
                    (b"x-first", b"1"),
                    (b"x-request-id", b"accepted"),
                    (b"x-last", b"3"),
                ]
                for source in (
                    pairs,
                    tuple(pairs),
                    iter(pairs),
                    [iter(p) for p in pairs],
                ):
                    with self.subTest(count=count, size=size, source=type(source)):
                        expected, _ = headers(pairs, config, {"x-request-id"})
                        observed, replay = headers(source, config, {"x-request-id"})
                        self.assertEqual(observed, expected)
                        self.assertEqual([tuple(pair) for pair in replay], pairs)
                        if source is pairs:
                            self.assertIs(replay, source)
