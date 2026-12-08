"""Public-path and bounded-header parity against the unmodified capture implementation."""

import unittest
from unittest.mock import Mock, patch

from api_logger import CallbackSink, LoggerConfig, instrument, metadata, shutdown
from api_logger.delivery import Runtime
from api_logger.pipeline import correlation
from api_logger.processing import headers, wsgi_headers


class MetadataAdapters(unittest.TestCase):
    def test_correlation_preserves_limits_names_order_and_first_occurrence(self):
        source = [
            (b"x-correlation-id", b"secondary"),
            (b"X-request-ID", b"bad id"),
            (b"x-request-id", b"later"),
            (b"x-alt", b"ok"),
            (b"k", b"trace"),
        ]
        env = {
            "HTTP_X_CORRELATION_ID": "secondary",
            "CONTENT_TYPE": "best",
            "HTTP_X_request_ID": "bad id",
            "HTTP_X_REQUEST_ID": "later",
            "HTTP_X-alt": "ok",
            "HTTP_K": "trace",
            "HTTP_X_UNDERSCORE": "mapped",
        }
        for limit, count in ((2, 64), (24, 1), (41, 2), (400, 4), (400, 64)):
            for request_names, trace_names in [
                (("X-Request-ID", "X-Correlation-ID"), ("Traceparent",)),
                (("Content-Type", "X_ALT"), ("K",)),
                (("X_underscore", "X-ALT"), ("K",)),
            ]:
                with self.subTest(
                    limit=limit, count=count, request_names=request_names
                ):
                    config = LoggerConfig(
                        max_header_bytes=limit,
                        max_header_count=count,
                        generate_request_id=False,
                        request_id_headers=request_names,
                        trace_id_headers=trace_names,
                    )
                    runtime = Runtime(config, CallbackSink(lambda e: None))
                    plan = metadata.MetadataPlan.select(runtime, "test")
                    seen, _ = headers(source, config, runtime.request_header_names)
                    matched, replay = headers(
                        source, config, plan.names, wire_names=plan.asgi_names
                    )
                    self.assertIs(replay, source)
                    self.assertEqual(
                        plan.state("GET", matched).ids, correlation(seen, config)
                    )
                    expected = correlation(
                        wsgi_headers(env, config, runtime.request_header_names), config
                    )
                    self.assertEqual(
                        plan.state("GET", wsgi_headers(env, config, plan.names)).ids,
                        expected,
                    )

    def test_one_shot_replay_keeps_duplicate_pairs(self):
        config = LoggerConfig(generate_request_id=False)
        plan = metadata.MetadataPlan.select(
            Runtime(config, CallbackSink(lambda e: None)), "asgi"
        )
        source = [
            (b"host", b"localhost"),
            (b"x-request-id", b"first"),
            (b"x-request-id", b"second"),
        ]
        observed, replay = headers(
            [iter(pair) for pair in source],
            config,
            plan.names,
            wire_names=plan.asgi_names,
        )
        self.assertEqual([tuple(pair) for pair in replay], source)
        self.assertEqual(plan.state("GET", observed).ids, {"request_id": "first"})

    def test_wsgi_adapter_applies_count_and_byte_limit_before_custom_header(self):
        from api_logger.wsgi import WSGILogger

        for budget, count, expected in ((22, 4, None), (23, 4, "ok"), (100, 2, None)):
            with self.subTest(budget=budget, count=count):
                rows = []
                config = LoggerConfig(
                    request_id_headers=("X-Key",),
                    generate_request_id=False,
                    max_header_bytes=budget,
                    max_header_count=count,
                )
                runtime = Runtime(config, CallbackSink(rows.append))

                def app(env, start_response):
                    start_response("200 OK", [])
                    return [b"x"]

                middleware = WSGILogger(app, runtime)
                try:
                    env = {
                        "REQUEST_METHOD": "GET",
                        "PATH_INFO": "/",
                        "CONTENT_TYPE": "a",
                        "HTTP_X": "xx",
                        "HTTP_X_key": "ok",
                        "HTTP_X_KEY": "later",
                    }
                    result = middleware(env, lambda *args: None)
                    self.assertEqual(list(result), [b"x"])
                    result.close()
                finally:
                    runtime.close()
                self.assertEqual([row.get("request_id") for row in rows], [expected])

    def test_disabled_correlation_replays_one_shot_headers_for_the_app(self):
        import asyncio

        from api_logger.asgi import ASGILogger

        claimed, delivered = [], []

        def pairs():
            for pair in [(b"first", b"1"), (b"second", b"2")]:
                claimed.append(pair)
                yield iter(pair)

        async def app(scope, receive, send):
            self.assertEqual(claimed, [(b"first", b"1")])
            delivered.extend(tuple(pair) for pair in scope["headers"])

        runtime = Runtime(
            LoggerConfig(enable_correlation=False, max_header_count=1),
            CallbackSink(lambda e: None),
        )
        middleware = ASGILogger(app, runtime)
        try:
            scope = {"type": "http", "method": "GET", "path": "/", "headers": pairs()}
            asyncio.run(middleware(scope, None, None))
        finally:
            runtime.close()
        self.assertEqual(delivered, [(b"first", b"1"), (b"second", b"2")])

    def test_exotic_metadata_is_not_sliced_when_reservation_is_refused(self):
        class CustomMethod(str):
            def __getitem__(self, key):
                raise AssertionError("unexpected application method access")

        runtime = Runtime(LoggerConfig(), CallbackSink(lambda e: None))
        plan = metadata.MetadataPlan.select(runtime, "asgi")
        plan.publish = Mock(side_effect=AssertionError("unexpected fast admission"))
        with patch.object(runtime, "reserve", return_value=None) as reserved:
            plan.state(CustomMethod("GET"), []).finish()
        reserved.assert_called_once_with()
        plan.publish.assert_not_called()
        self.assertEqual(runtime.counts["dropped"], 0)

    def test_runtime_without_direct_publication_delivers_a_single_complete_snapshot(
        self,
    ):
        for publish in (None, Mock(return_value=False)):
            with self.subTest(publish=publish):
                rows = []
                runtime = Runtime(
                    LoggerConfig(generate_request_id=False), CallbackSink(rows.append)
                )
                plan = metadata.MetadataPlan.select(runtime, "wsgi")
                plan.publish = publish
                try:
                    runtime.start()
                    state = plan.state("POST", [("x-request-id", "fallback")])
                    state.route = "/item"
                    state.status_code = 201
                    state.response_started = state.started
                    state.finish()
                    state.finish("incomplete")
                finally:
                    runtime.close()
                self.assertEqual(len(rows), 1)
                self.assertEqual(
                    (
                        rows[0]["request_id"],
                        rows[0]["route"],
                        rows[0]["status_code"],
                        rows[0]["outcome"],
                    ),
                    ("fallback", "/item", 201, "complete"),
                )

    def test_direct_and_reserved_handoff_errors_drop_once_and_release_capacity(self):
        for phase in ("publish", "emit"):
            with self.subTest(phase=phase):
                rows = []
                runtime = Runtime(LoggerConfig(), CallbackSink(rows.append))
                plan = metadata.MetadataPlan.select(runtime, "wsgi")
                error = RuntimeError("simulated handoff failure")
                plan.publish = Mock(side_effect=error) if phase == "publish" else None
                try:
                    runtime.start()
                    with patch.object(runtime, "emit", side_effect=error):
                        state = plan.state("GET", [])
                        state.finish()
                        state.finish()
                    status = runtime.status()
                    self.assertEqual(status["diagnostics"]["processing_error"], 1)
                    self.assertEqual(status["dropped"], 1)
                    self.assertEqual(status["pending_count"], 0)
                    self.assertEqual(status["pending_bytes"], 0)
                    plan.publish = None
                    plan.state("GET", []).finish()
                finally:
                    runtime.close()
                self.assertEqual(len(rows), 1)

    def test_default_metadata_observer_on_real_frameworks(self):
        from fastapi import FastAPI
        from flask import Flask
        from starlette.testclient import TestClient

        for fw in ("flask", "fastapi"):
            with self.subTest(fw=fw):
                rows = []
                if fw == "flask":
                    app = Flask(__name__)

                    @app.get("/items/<int:item>")
                    def item(item):
                        return {"value": item}
                else:
                    app = FastAPI()

                    @app.get("/items/{item}")
                    async def item(item: int):
                        return {"value": item}

                wrapped = instrument(app, sink=CallbackSink(rows.append))
                client = wrapped.test_client() if fw == "flask" else TestClient(wrapped)
                try:
                    target = (
                        "api_logger."
                        + ("wsgi" if fw == "flask" else "asgi")
                        + ".RequestState"
                    )
                    with patch(
                        target, side_effect=AssertionError("generic state allocated")
                    ):
                        result = client.get(
                            "/items/41", headers={"X-Request-ID": "portable"}
                        )
                        self.assertEqual(
                            result.get_json() if fw == "flask" else result.json(),
                            {"value": 41},
                        )
                        result.close()
                finally:
                    shutdown(wrapped)
                self.assertEqual(len(rows), 1)
                self.assertEqual(
                    rows[0]["route"],
                    "/items/<int:item>" if fw == "flask" else "/items/{item}",
                )
                self.assertEqual(
                    (rows[0]["framework"], rows[0]["request_id"], rows[0]["outcome"]),
                    (fw, "portable", "complete"),
                )
                self.assertLessEqual(
                    rows[0]["response_start_seconds"], rows[0]["duration_seconds"]
                )

    def test_policy_context_and_client_metadata_keep_generic_semantics(self):
        for options in (
            {"enable_logging_context": True},
            {"capture_client_ip": True},
            {
                "policy": {
                    "rules": [{"match": {"method": "GET"}, "set": {"log": False}}]
                }
            },
            {"status_codes": [302]},
            {"capture_headers": True},
        ):
            with self.subTest(options=options):
                runtime = Runtime(LoggerConfig(**options), CallbackSink(lambda e: None))
                self.assertIsNone(metadata.MetadataPlan.select(runtime, "framework"))


if __name__ == "__main__":
    unittest.main()
