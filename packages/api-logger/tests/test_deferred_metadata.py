"""Response completion owns immutable metadata; encoding can run on its worker."""

import sys
import threading
import unittest
import weakref
from datetime import datetime, timezone
from unittest.mock import patch

from test_core import wait_for

from api_logger import CallbackSink, LoggerConfig
from api_logger.delivery import _METADATA_ENCODER, Runtime
from api_logger.events import MetadataSnapshot
from api_logger.pipeline import RequestState


class DeferredMetadata(unittest.TestCase):
    def test_bound_includes_unicode_snapshot_and_encoding_overlap(self):
        snapshot = self.snapshot(
            route="\U0001f680" * 256,
            policy_reason="\U0001f30d" * 256,
            request_id=None,
            trace_id=None,
            client_ip=None,
        )
        text = _METADATA_ENCODER(snapshot.to_event())
        data = text.encode("ascii")
        retained = {id(value): value for value in snapshot}
        overlap = (
            sys.getsizeof(snapshot)
            + sum(sys.getsizeof(value) for value in retained.values())
            + sys.getsizeof(text)
            + sys.getsizeof(data)
        )
        self.assertGreaterEqual(snapshot.byte_bound(), overlap)

    def snapshot(self, **changes):
        return MetadataSnapshot(
            datetime.now(timezone.utc),
            "asgi",
            "GET",
            "/known",
            200,
            "complete",
            0.1,
            0.01,
            "request",
            "trace",
            "reason",
            "127.0.0.1",
        )._replace(**changes)

    def test_snapshot_bound_covers_unicode_and_rejects_unknown_types(self):
        snapshot = self.snapshot(route='\U0001f680\x00"\\' * 256)
        self.assertGreaterEqual(
            snapshot.byte_bound(),
            len(_METADATA_ENCODER(snapshot.to_event()).encode("ascii")),
        )
        for changes in (
            {"timestamp": "invalid"},
            {"status_code": True},
            {"status_code": 1000},
            {"duration_seconds": float("nan")},
            {"response_start_seconds": 1},
            {"route": ["mutable"]},
        ):
            with self.subTest(changes=changes):
                self.assertIsNone(self.snapshot(**changes).byte_bound())
        self.assertIsNotNone(
            self.snapshot(status_code=None, duration_seconds=None).byte_bound()
        )

    def test_invalid_snapshot_conversion_releases_reservation(self):
        runtime = Runtime(LoggerConfig(), CallbackSink(lambda event: None))
        self.addCleanup(runtime.close)
        self.assertFalse(runtime.emit(self.snapshot(timestamp="invalid")))
        self.assertEqual(runtime.status()["pending_count"], 0)
        self.assertEqual(runtime.status()["pending_bytes"], 0)
        self.assertEqual(runtime.status()["dropped"], 1)
        self.assertEqual(runtime.status()["diagnostics"]["encoding_error"], 1)

    def test_small_limit_encodes_valid_snapshot_without_deferred_allocation(self):
        events = []
        runtime = Runtime(
            LoggerConfig(max_event_bytes=512), CallbackSink(events.append)
        )
        self.addCleanup(runtime.close)
        snapshot = self.snapshot()
        self.assertGreater(snapshot.byte_bound(), 512)
        self.assertTrue(runtime.emit(snapshot, metadata_only=True))
        wait_for(lambda: runtime.status()["delivered"] == 1)
        self.assertEqual(events, [snapshot.to_event()])

    def test_worker_oversize_is_counted_without_invoking_sink(self):
        events = []
        runtime = Runtime(LoggerConfig(), CallbackSink(events.append))
        self.addCleanup(runtime.close)
        with patch(
            "api_logger.delivery._METADATA_ENCODER",
            return_value="x" * (runtime.config.max_event_bytes + 1),
        ):
            self.assertTrue(runtime.emit(self.snapshot(), metadata_only=True))
            wait_for(lambda: runtime.status()["pending_count"] == 0)
        self.assertEqual(events, [])
        self.assertEqual(runtime.status()["dropped"], 1)
        self.assertEqual(runtime.status()["pending_bytes"], 0)

    def test_worker_releases_encoded_payload_when_delivery_finishes(self):
        encoded = []

        # Builtin bytes do not support weak references. Observe the same
        # worker ownership with a weak-referenceable encoded byte buffer.
        class TrackedBytes(bytearray):
            pass

        class TrackedText(str):
            def encode(self, encoding):
                buffer = TrackedBytes(super().encode(encoding))
                encoded.append(weakref.ref(buffer))
                return buffer

        def encode(event):
            return TrackedText(_METADATA_ENCODER(event))

        runtime = Runtime(LoggerConfig(), CallbackSink(lambda event: None))
        self.addCleanup(runtime.close)
        with patch("api_logger.delivery._METADATA_ENCODER", encode):
            self.assertTrue(runtime.emit(self.snapshot(), metadata_only=True))
            wait_for(lambda: runtime.status()["delivered"] == 1)
        self.assertEqual(runtime.status()["pending_bytes"], 0)
        self.assertIsNone(encoded[0]())

    def test_shutdown_accounts_for_snapshot_held_during_encoding(self):
        entered, release = threading.Event(), threading.Event()
        events = []
        runtime = Runtime(
            LoggerConfig(flush_timeout_seconds=0.01), CallbackSink(events.append)
        )
        self.addCleanup(runtime.close)
        self.addCleanup(release.set)

        def encode(event):
            entered.set()
            release.wait(2)
            return _METADATA_ENCODER(event)

        with patch("api_logger.delivery._METADATA_ENCODER", side_effect=encode):
            snapshot = self.snapshot()
            runtime.emit(snapshot, metadata_only=True)
            self.assertTrue(entered.wait(1))
            runtime.close()
            status = runtime.status()
            self.assertEqual(status["unflushed"], 1)
            self.assertEqual(status["pending_count"], 1)
            self.assertEqual(status["pending_bytes"], snapshot.byte_bound())
            release.set()
            runtime.worker.join(1)
        self.assertFalse(runtime.worker.is_alive())
        self.assertEqual(runtime.status()["pending_bytes"], 0)
        self.assertEqual(events, [snapshot.to_event()])

    def test_encoding_runs_on_delivery_worker_and_preserves_completion_snapshot(self):
        entered, release = threading.Event(), threading.Event()
        events, encoding_threads = [], []

        def sink(event):
            if not events:
                entered.set()
                release.wait(2)
            events.append(event)

        runtime = Runtime(LoggerConfig(), CallbackSink(sink))
        self.addCleanup(runtime.close)
        self.addCleanup(release.set)
        runtime.emit({"seed": True})
        self.assertTrue(entered.wait(1))

        def encode(event):
            encoding_threads.append(threading.get_ident())
            return _METADATA_ENCODER(event)

        with patch("api_logger.delivery._METADATA_ENCODER", side_effect=encode):
            state = RequestState(
                runtime, "asgi", "GET", "/private", [("x-request-id", "original")]
            )
            state.route, state.status_code = "/known", 201
            before = datetime.now(timezone.utc)
            state.finish()
            after = datetime.now(timezone.utc)
            self.assertTrue(state.done)
            self.assertEqual(encoding_threads, [])
            state.ids["request_id"] = "changed"
            state.route = "/changed"
            state.status_code = 500
            release.set()
            wait_for(lambda: runtime.status()["delivered"] == 2)
        self.assertEqual(events[1]["request_id"], "original")
        self.assertEqual(events[1]["route"], "/known")
        self.assertEqual(events[1]["status_code"], 201)
        timestamp = datetime.fromisoformat(events[1]["timestamp"])
        self.assertLessEqual(before, timestamp)
        self.assertLessEqual(timestamp, after)
        self.assertEqual(encoding_threads, [runtime.worker.ident])
        self.assertEqual(runtime.status()["pending_bytes"], 0)

    def test_worker_encoding_error_drops_once_and_allows_future_delivery(self):
        events = []
        runtime = Runtime(LoggerConfig(), CallbackSink(events.append))
        self.addCleanup(runtime.close)
        state = RequestState(runtime, "asgi", "GET", "/", [])
        with patch(
            "api_logger.delivery._METADATA_ENCODER", side_effect=ValueError("private")
        ):
            state.finish()
            wait_for(lambda: runtime.status()["pending_count"] == 0)
        self.assertEqual(runtime.status()["dropped"], 1)
        self.assertEqual(runtime.status()["failed"], 0)
        self.assertEqual(runtime.status()["circuit"], "healthy")
        RequestState(runtime, "asgi", "GET", "/", []).finish()
        wait_for(lambda: runtime.status()["delivered"] == 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(runtime.status()["pending_bytes"], 0)

    def test_small_event_limit_keeps_immediate_rejection(self):
        runtime = Runtime(
            LoggerConfig(max_event_bytes=8), CallbackSink(lambda event: None)
        )
        self.addCleanup(runtime.close)
        RequestState(runtime, "asgi", "GET", "/", []).finish()
        self.assertEqual(runtime.status()["accepted"], 0)
        self.assertEqual(runtime.status()["dropped"], 1)
        self.assertEqual(runtime.status()["pending_bytes"], 0)
