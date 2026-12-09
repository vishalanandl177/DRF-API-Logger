"""Completed metadata and ordinary events share one delivery budget and FIFO."""

import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event
from unittest.mock import patch

from test_core import wait_for
from test_queue_faults import FailingQueue

from api_logger import LoggerConfig
from api_logger.delivery import _METADATA_ENCODER, Runtime
from api_logger.events import MetadataSnapshot


class RecordingSink:
    def __init__(self):
        self.data = []

    def emit(self, event):
        self.data.append(event.data)


class BlockingSink(RecordingSink):
    def __init__(self):
        super().__init__()
        self.entered = Event()
        self.release = Event()
        self.first_size = None

    def emit(self, event):
        if self.first_size is None:
            self.first_size = len(event.data)
            self.entered.set()
            self.release.wait(5)
        super().emit(event)


def submit(runtime, route="/", *, status=200, started=1.0, response_started=None):
    return runtime.publish_metadata(
        "flask",
        "GET",
        route,
        status,
        "complete",
        started,
        response_started,
        "request",
        "trace",
        "policy",
        "127.0.0.1",
    )


class MetadataPublication(unittest.TestCase):
    def paused_runtime(self, **options):
        # Without a consumer, unpublished reservations and queued items can
        # be inspected together while real producer threads compete for space.
        runtime = Runtime(LoggerConfig(**options), RecordingSink())
        runtime.state = "running"
        self.addCleanup(runtime.close)
        return runtime

    def test_failed_queue_append_is_counted_once_without_generic_replay(self):
        sink = RecordingSink()
        runtime = Runtime(LoggerConfig(queue_capacity=1), sink)
        runtime.queue = FailingQueue()
        runtime.start()
        self.addCleanup(runtime.close)

        self.assertTrue(submit(runtime, "/dropped"))
        status = runtime.status()
        self.assertEqual((status["accepted"], status["dropped"]), (0, 1))
        self.assertEqual((status["pending_count"], status["pending_bytes"]), (0, 0))
        self.assertEqual(status["diagnostics"]["enqueue_error"], 1)
        self.assertTrue(submit(runtime, "/next"))
        wait_for(lambda: runtime.status()["delivered"] == 1)
        self.assertEqual([json.loads(data)["route"] for data in sink.data], ["/next"])

    def test_live_metadata_and_unpublished_generic_claim_same_capacity(self):
        runtime = self.paused_runtime(queue_capacity=12)
        tickets = [runtime.reserve() for _ in range(4)]

        def publish(index):
            if index % 3:
                submit(runtime)
            else:
                runtime.emit({"sequence": index})

        with ThreadPoolExecutor(max_workers=8) as workers:
            list(workers.map(publish, range(40)))
        for ticket in tickets:
            self.assertTrue(runtime.emit({"reserved": True}, ticket))

        status = runtime.status()
        self.assertEqual((status["accepted"], status["dropped"]), (12, 32))
        self.assertEqual(status["pending_count"], 12)
        self.assertLessEqual(status["pending_bytes"], runtime.config.queue_max_bytes)
        runtime.close()
        status = runtime.status()
        self.assertEqual(status["unflushed"], 12)
        self.assertEqual((status["pending_count"], status["pending_bytes"]), (0, 0))

    def test_overload_skips_snapshot_creation_and_honors_shared_byte_limit(self):
        runtime = self.paused_runtime(
            queue_capacity=100, queue_max_bytes=12288, max_event_bytes=8192
        )
        self.assertTrue(submit(runtime))
        with patch("api_logger.delivery.MetadataSnapshot") as constructor:
            self.assertTrue(submit(runtime))
            self.assertIsNone(runtime.reserve())
        constructor.assert_not_called()
        status = runtime.status()
        self.assertEqual((status["accepted"], status["dropped"]), (1, 2))

    def test_unicode_metadata_has_the_same_byte_bound_and_exact_wire_encoding(self):
        route = "/\x00\u00e9\ud800\U0001f680"
        date = datetime(2030, 1, 2, 3, 4, tzinfo=timezone.utc)
        expected = MetadataSnapshot(
            date,
            "flask",
            "GET",
            route,
            201,
            "complete",
            1.5,
            0.25,
            "request",
            "trace",
            "policy",
            "127.0.0.1",
        )
        runtime = self.paused_runtime()
        with (
            patch("api_logger.delivery.datetime") as clock,
            patch("api_logger.delivery.perf_counter", return_value=11.5),
        ):
            clock.now.return_value = date
            self.assertTrue(
                submit(runtime, route, status=201, started=10.0, response_started=10.25)
            )
        clock.now.assert_called_once_with(timezone.utc)
        self.assertEqual(runtime.status()["pending_bytes"], expected.byte_bound())
        # Drain through the real worker after recording the queued snapshot charge.
        runtime.state = "closing"
        runtime.close_deadline = time.monotonic() + 2
        runtime._run(runtime.generation)
        self.assertEqual(
            runtime.sink.data, [_METADATA_ENCODER(expected.to_event()).encode("ascii")]
        )
        self.assertEqual(runtime.status()["pending_bytes"], 0)

    def test_unsupported_fields_and_lifecycle_decline_without_reserving(self):
        class UserString(str):
            def __len__(self):
                raise AssertionError("admission invoked a user hook")

        runtime = self.paused_runtime()
        for options in (
            {"route": UserString("/")},
            {"status": True},
            {"started": 1},
            {"started": float("inf")},
            {"response_started": 1},
        ):
            with self.subTest(options=options):
                self.assertFalse(submit(runtime, **options))
        for field, value in (
            ("pid", -1),
            ("state", "created"),
            ("_startup_retry_at", 0.0),
            ("circuit", "half-open"),
        ):
            with self.subTest(field=field), patch.object(runtime, field, value):
                self.assertFalse(submit(runtime))
        small = self.paused_runtime(max_event_bytes=128)
        self.assertFalse(submit(small))
        for candidate in (runtime, small):
            status = candidate.status()
            self.assertEqual((status["pending_count"], status["pending_bytes"]), (0, 0))
            self.assertEqual((status["accepted"], status["dropped"]), (0, 0))

    def test_stalled_sink_charges_encoded_bytes_and_preserves_mixed_fifo(self):
        sink = BlockingSink()
        runtime = Runtime(LoggerConfig(queue_capacity=3), sink)
        runtime.start()
        self.addCleanup(runtime.close)
        self.addCleanup(sink.release.set)
        self.assertTrue(submit(runtime, "/one"))
        self.assertTrue(sink.entered.wait(2))
        self.assertEqual(runtime.status()["pending_bytes"], sink.first_size)
        self.assertTrue(runtime.emit({"sequence": 2}))
        self.assertTrue(submit(runtime, "/three"))
        self.assertTrue(submit(runtime, "/dropped"))
        self.assertEqual(runtime.status()["pending_count"], 3)
        sink.release.set()
        wait_for(lambda: runtime.status()["delivered"] == 3)
        events = [json.loads(data) for data in sink.data]
        self.assertEqual(
            [event.get("route", event.get("sequence")) for event in events],
            ["/one", 2, "/three"],
        )
        self.assertEqual(runtime.status()["pending_bytes"], 0)
        self.assertEqual(runtime.status()["dropped"], 1)

    def test_slow_shutdown_counts_unflushed_and_releases_the_inflight_charge(self):
        sink = BlockingSink()
        runtime = Runtime(LoggerConfig(flush_timeout_seconds=0.01), sink)
        runtime.start()
        self.addCleanup(runtime.close)
        self.addCleanup(sink.release.set)
        for _ in range(4):
            self.assertTrue(submit(runtime))
        self.assertTrue(sink.entered.wait(2))
        runtime.close()
        self.assertEqual(runtime.status()["pending_count"], 1)
        self.assertEqual(runtime.status()["unflushed"], 4)
        sink.release.set()
        runtime.worker.join(2)
        self.assertFalse(runtime.worker.is_alive())
        self.assertEqual(len(sink.data), 1)
        self.assertEqual(runtime.status()["pending_bytes"], 0)

    def test_worker_exit_delegates_probe_then_delivers_new_metadata(self):
        class ExitOnce(RecordingSink):
            first = True

            def emit(self, event):
                if self.first:
                    self.first = False
                    raise SystemExit
                super().emit(event)

        sink = ExitOnce()
        runtime = Runtime(LoggerConfig(recovery_initial_backoff_seconds=0.001), sink)
        runtime.start()
        self.addCleanup(runtime.close)
        self.assertTrue(submit(runtime, "/lost"))
        wait_for(lambda: runtime.status()["worker_restarts"] > 0)
        self.assertFalse(submit(runtime))
        wait_for(lambda: time.monotonic() >= runtime.retry_at)
        self.assertTrue(runtime.emit({"probe": True}))
        wait_for(lambda: runtime.status()["delivered"] == 1)
        self.assertTrue(submit(runtime, "/next"))
        wait_for(lambda: runtime.status()["delivered"] == 2)
        self.assertEqual(runtime.status()["failed"], 1)
        probe, completion = map(json.loads, sink.data)
        self.assertEqual(probe, {"probe": True})
        self.assertEqual(completion["route"], "/next")
