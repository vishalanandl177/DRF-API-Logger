"""A failed queue admission or wake must not lose ownership of a ticket."""

import time
import unittest
from collections import deque
from unittest.mock import patch

from api_logger import CallbackSink, LoggerConfig
from api_logger.delivery import Runtime
from api_logger.pipeline import RequestState


def wait_for(check):
    deadline = time.monotonic() + 2
    while not check():
        if time.monotonic() >= deadline:
            raise AssertionError("delivery worker did not settle")
        time.sleep(0.002)


class FailingQueue(deque):
    fail = True

    def append(self, item):
        if self.fail:
            self.fail = False
            raise MemoryError("one synthetic queue allocation failure")
        super().append(item)


def finished_request(runtime):
    state = RequestState(runtime, "flask", "GET", "/resource", [])
    state.route = "/resource"
    state.status_code = 200
    state.finish()


class QueueFaults(unittest.TestCase):
    def test_append_failure_releases_ticket_counts_once_and_allows_next_event(self):
        seen = []
        runtime = Runtime(LoggerConfig(queue_capacity=1), CallbackSink(seen.append))
        runtime.queue = FailingQueue()
        runtime.start()
        try:
            self.assertFalse(runtime.emit({"sequence": 1}))
            status = runtime.status()
            self.assertEqual((status["pending_bytes"], status["pending_count"]), (0, 0))
            self.assertEqual((status["accepted"], status["dropped"]), (0, 1))
            self.assertEqual(status["diagnostics"]["enqueue_error"], 1)
            self.assertEqual(seen, [])
            self.assertTrue(runtime.emit({"sequence": 2}))
            wait_for(lambda: runtime.status()["delivered"] == 1)
            self.assertEqual(seen, [{"sequence": 2}])
        finally:
            runtime.close()

    def test_failed_wake_after_real_request_keeps_its_owned_event(self):
        seen = []
        runtime = Runtime(LoggerConfig(queue_capacity=1), CallbackSink(seen.append))
        runtime.start()
        try:
            wait_for(lambda: runtime.waiting)
            with patch.object(
                runtime.wake,
                "set",
                side_effect=RuntimeError("one synthetic wake fault"),
            ):
                finished_request(runtime)
            wait_for(lambda: runtime.status()["delivered"] == 1)
            self.assertTrue(runtime.emit({"sequence": 2}))
            wait_for(lambda: runtime.status()["delivered"] == 2)
            status = runtime.status()
            self.assertEqual((status["pending_bytes"], status["pending_count"]), (0, 0))
            self.assertEqual(
                (status["accepted"], status["dropped"], status["failed"]), (2, 0, 0)
            )
            self.assertEqual(status["diagnostics"]["wake_error"], 1)
            self.assertEqual(
                [seen[0]["route"], seen[1]], ["/resource", {"sequence": 2}]
            )
        finally:
            runtime.close()

    def test_failed_recovery_ticket_does_not_leave_a_half_open_circuit(self):
        class Registry(dict):
            fail = True

            def __setitem__(self, key, value):
                if self.fail:
                    self.fail = False
                    raise MemoryError("one synthetic ledger allocation fault")
                super().__setitem__(key, value)

        seen = []
        runtime = Runtime(LoggerConfig(queue_capacity=1), CallbackSink(seen.append))
        runtime.start()
        try:
            with runtime.lock:
                runtime.tickets = Registry()
                runtime.circuit = "open"
                runtime.retry_at = 0
            self.assertFalse(runtime.emit({"sequence": 1}))
            status = runtime.status()
            self.assertEqual(status["circuit"], "open")
            self.assertEqual(
                (status["pending_count"], status["pending_bytes"], status["dropped"]),
                (0, 0, 1),
            )
            self.assertTrue(runtime.emit({"sequence": 2}))
            wait_for(lambda: runtime.status()["delivered"] == 1)
            self.assertEqual(runtime.status()["circuit"], "healthy")
            self.assertEqual(seen, [{"sequence": 2}])
        finally:
            runtime.close()


if __name__ == "__main__":
    unittest.main()
