"""A reusable real Django handler whose middleware survives configuration changes."""

from contextlib import ExitStack
from unittest.mock import Mock, patch

from asgiref.sync import async_to_sync
from django.test import AsyncClient, Client, override_settings

from drf_api_logger import API_LOGGER_SIGNAL
from tests.test_flag_contracts import BASE


class NativeFixture:
    def __init__(self, testcase, protocol, options):
        self.testcase, self.events = testcase, []
        self.worker = Mock()
        self.stack = ExitStack()
        self.stack.enter_context(override_settings(**{**BASE, **options}))
        self.stack.enter_context(
            patch("drf_api_logger.apps.LOGGER_THREAD", self.worker)
        )
        self.listener = lambda **event: self.events.append(event)
        API_LOGGER_SIGNAL.listen += self.listener
        self.stack.callback(self.disconnect)
        testcase.addCleanup(self.stack.close)
        self.client = Client() if protocol == "wsgi" else AsyncClient()
        self.post = (
            self.client.post if protocol == "wsgi" else async_to_sync(self.client.post)
        )

    def disconnect(self):
        API_LOGGER_SIGNAL.listen -= self.listener

    def request(self, path="/nested/echo/", body=b'{"account":"visible"}'):
        before = len(self.events)
        self.worker.reset_mock()
        response = self.post(
            path,
            data=body,
            content_type="application/json",
            headers={"User-Agent": "Contract/1"},
        )
        self.testcase.assertEqual(response.status_code, 201)
        self.testcase.assertEqual(response.content, body)
        return self.events[before:], self.worker.put_log_data.call_args_list


def stable(event):
    return {
        key: value
        for key, value in event.items()
        if key not in ("added_on", "execution_time")
    }
