"""Real alternate-database persistence and independent signal/policy controls."""

from itertools import product
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.test import AsyncClient, Client, TestCase, override_settings

from drf_api_logger import API_LOGGER_SIGNAL
from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase
from drf_api_logger.models import APILogsModel
from tests.test_flag_contracts import BASE


def transform(event):
    return {**event, "api": "/transformed/"}


def drop(event):
    return None


def fail(event):
    raise RuntimeError("private handler failure")


class DatabaseContracts(TestCase):
    databases = frozenset({"default", "contract_logs"})

    def exercise(self, protocol, database, signal, policy, handler):
        events = []

        def listener(**event):
            events.append(event)

        options = {
            **BASE,
            "DRF_API_LOGGER_DATABASE": database,
            "DRF_API_LOGGER_SIGNAL": signal,
            "DRF_API_LOGGER_DEFAULT_DATABASE": "contract_logs",
            "DRF_API_LOGGER_POLICY": policy,
            "DRF_API_LOGGER_CUSTOM_HANDLER": "tests.test_flag_database." + handler,
        }
        with (
            override_settings(**options),
            patch("drf_api_logger.insert_log_into_database.signal.signal"),
        ):
            worker = InsertLogIntoDatabase()
            API_LOGGER_SIGNAL.listen += listener
            try:
                with patch("drf_api_logger.apps.LOGGER_THREAD", worker):
                    client = Client() if protocol == "wsgi" else AsyncClient()
                    post = (
                        client.post
                        if protocol == "wsgi"
                        else async_to_sync(client.post)
                    )
                    response = post(
                        "/echo/", data=b'{"ok":1}', content_type="application/json"
                    )
                worker._start_bulk_insertion()
            finally:
                API_LOGGER_SIGNAL.listen -= listener
                worker.shutdown()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.content, b'{"ok":1}')
        decision = policy.get("default", {}) if policy else {}
        wanted_signal = (
            signal and decision.get("log", True) and decision.get("signal", True)
        )
        wanted_database = (
            database and decision.get("log", True) and decision.get("database", True)
        )
        self.assertEqual(len(events), int(wanted_signal))
        if events:
            self.assertTrue(events[0]["api"].endswith("/echo/"))
            self.assertNotIn("private handler failure", str(events))
        self.assertEqual(APILogsModel.objects.using("default").count(), 0)
        stored = APILogsModel.objects.using("contract_logs")
        self.assertEqual(
            stored.count(), int(wanted_database and handler == "transform")
        )
        if stored.exists():
            self.assertEqual(stored.get().api, "/transformed/")
        self.assertEqual(worker.get_status()["queue_bytes"], 0)


def add_case(protocol, database, signal, policy_name, policy, handler):
    def test(self):
        self.exercise(protocol, database, signal, policy, handler)

    test.__name__ = f"test_{protocol}__db{int(database)}_signal{int(signal)}__{policy_name}__{handler}"
    test.contract = {
        "framework": "django",
        "protocol": protocol,
        "flag": "DRF_API_LOGGER_DEFAULT_DATABASE",
        "aspect": "behavior",
        "interaction_flags": [
            "DRF_API_LOGGER_DATABASE",
            "DRF_API_LOGGER_SIGNAL",
            "DRF_API_LOGGER_POLICY",
            "DRF_API_LOGGER_CUSTOM_HANDLER",
        ],
    }
    setattr(DatabaseContracts, test.__name__, test)


for _protocol, _database, _signal, (_name, _policy), _handler in product(
    ("wsgi", "asgi"),
    (False, True),
    (False, True),
    (
        ("none", None),
        ("no_log", {"default": {"log": False}}),
        ("no_signal", {"default": {"signal": False}}),
        ("no_database", {"default": {"database": False}}),
    ),
    ("transform", "drop", "fail"),
):
    add_case(_protocol, _database, _signal, _name, _policy, _handler)
