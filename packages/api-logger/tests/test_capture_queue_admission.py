import threading
import time
import unittest
from wsgiref.util import setup_testing_defaults

from api_logger import CallbackSink, LoggerConfig, get_status, instrument, shutdown


class CaptureQueueAdmission(unittest.TestCase):
    def test_full_queue_drops_capture_without_interrupting_requests(self):
        entered, release = threading.Event(), threading.Event()
        delivered = []

        def consume(event):
            delivered.append(event["request_id"])
            if event["request_id"] == "first":
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test did not release the blocked callback")

        def app(environ, start_response):
            start_response("201 Created", [("Content-Type", "text/plain")])
            return [environ["HTTP_X_REQUEST_ID"].encode("ascii")]

        wrapped = instrument(
            app,
            protocol="wsgi",
            config=LoggerConfig(capture_query=True, queue_capacity=1),
            sink=CallbackSink(consume),
        )

        def request(request_id):
            env = {"HTTP_X_REQUEST_ID": request_id, "QUERY_STRING": "page=2"}
            setup_testing_defaults(env)
            statuses = []
            result = wrapped(
                env, lambda status, headers, exc_info=None: statuses.append(status)
            )
            try:
                self.assertEqual(b"".join(result), request_id.encode("ascii"))
            finally:
                result.close()
            self.assertEqual(statuses, ["201 Created"])

        try:
            request("first")
            self.assertTrue(entered.wait(2))
            request("over-capacity")
            status = get_status(wrapped)
            self.assertEqual(
                (status["accepted"], status["pending_count"], status["dropped"]),
                (1, 1, 1),
            )
            release.set()
            deadline = time.monotonic() + 2
            while get_status(wrapped)["delivered"] != 1:
                if time.monotonic() >= deadline:
                    self.fail("delivery worker did not release the first reservation")
                time.sleep(0.002)
            request("next")
        finally:
            release.set()
            shutdown(wrapped)
        self.assertEqual(delivered, ["first", "next"])
        status = get_status(wrapped)
        self.assertEqual(
            (status["delivered"], status["dropped"], status["pending_bytes"]), (2, 1, 0)
        )
