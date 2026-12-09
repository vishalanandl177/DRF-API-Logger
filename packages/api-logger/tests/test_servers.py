import http.client
import importlib.util
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_core import wait_for


@unittest.skipUnless(
    importlib.util.find_spec("uvicorn") and importlib.util.find_spec("waitress"),
    "dedicated server environments install uvicorn and waitress",
)
class RealServers(unittest.TestCase):
    def server(self, mode):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        output = Path(directory.name) / "events.jsonl"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        process = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).with_name("server_fixture.py")),
                mode,
                str(port),
                str(output),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def cleanup():
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

        self.addCleanup(cleanup)
        deadline = time.monotonic() + 10
        while True:
            self.assertIsNone(process.poll(), "server exited before ready")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                if time.monotonic() > deadline:
                    self.fail("server did not become ready")
                time.sleep(0.02)
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(connection.close)
        return connection, output

    def event(self, output):
        wait_for(lambda: output.exists() and output.stat().st_size > 0)
        return json.loads(output.read_text().splitlines()[0])

    def test_real_flask_json_input(self):
        connection, output = self.server("flask")
        body = b'{"password":"secret","ok":1}'
        connection.request(
            "POST", "/echo", body=body, headers={"Content-Type": "application/json"}
        )
        response = connection.getresponse()
        self.assertEqual(json.loads(response.read()), {"password": "secret", "ok": 1})
        event = self.event(output)
        self.assertEqual(event["request_body"]["password"], "***FILTERED***")
        self.assertEqual(event["route"], "/echo")

    def test_real_wsgi_file_wrapper(self):
        connection, output = self.server("wsgi")
        connection.request("GET", "/file")
        self.assertEqual(connection.getresponse().read(), b"synthetic file bytes")
        self.assertEqual(self.event(output)["outcome"], "handoff")

    def test_real_flask_stream_without_content_length(self):
        connection, output = self.server("flask-stream")
        connection.request("GET", "/stream")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIsNone(response.getheader("Content-Length"))
        self.assertEqual(response.read(), b"data: first\n\ndata: second\n\n")
        closed = output.with_suffix(".closed")
        wait_for(lambda: closed.exists() and closed.stat().st_size > 0)
        self.assertEqual(closed.read_bytes(), b"closed\n")
        event = self.event(output)
        self.assertEqual(
            (event["framework"], event["route"], event["outcome"]),
            ("flask", "/stream", "complete"),
        )
        self.assertEqual(len(output.read_text().splitlines()), 1)

    def test_real_asgi_stream_and_duplicate_headers(self):
        connection, output = self.server("asgi")
        connection.request("GET", "/")
        response = connection.getresponse()
        self.assertEqual(
            len(
                [
                    value
                    for name, value in response.getheaders()
                    if name.lower() == "set-cookie"
                ]
            ),
            2,
        )
        self.assertEqual(response.read(), b'{"token":"secret"}')
        event = self.event(output)
        self.assertNotIn("secret", json.dumps(event))
        self.assertEqual(event["response_body"]["token"], "***FILTERED***")
