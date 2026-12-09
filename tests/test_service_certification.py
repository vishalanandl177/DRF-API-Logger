"""Defaults, boundaries and lifetimes of native services, with real HTTP controls."""

import importlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.admin import AdminSite
from django.test import Client, SimpleTestCase, override_settings
from django.urls import clear_url_caches

from drf_api_logger.configuration import check_configuration
from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase
from drf_api_logger.metrics import rules
from tests.contract_fixtures import NativeFixture

WORKER = {
    "DRF_LOGGER_INTERVAL": (10, 2, "DRF_LOGGER_INTERVAL"),
    "DRF_LOGGER_QUEUE_MAX_SIZE": (50, 2, "DRF_LOGGER_QUEUE_MAX_SIZE"),
    "DRF_LOGGER_QUEUE_MAX_BYTES": (None, 2048, "_byte_limit"),
    "DRF_LOGGER_RECOVERY_ENABLED": (False, True, "_recovery_enabled"),
    "DRF_API_LOGGER_DEFAULT_DATABASE": (
        "default",
        "contract_logs",
        "DRF_API_LOGGER_DEFAULT_DATABASE",
    ),
    "DRF_API_LOGGER_CUSTOM_HANDLER": (
        None,
        "tests.test_flag_services.transform",
        "custom_handler",
    ),
}


class ServiceCertification(SimpleTestCase):
    databases = frozenset({"default"})

    def worker(self, flag, value, omit=False):
        with (
            override_settings(**{flag: value}),
            patch("drf_api_logger.insert_log_into_database.signal.signal"),
        ):
            if omit:
                delattr(settings, flag)
            return InsertLogIntoDatabase()

    def exercise_worker(self, flag):
        default, changed, attribute = WORKER[flag]
        omitted = self.worker(flag, default, omit=True)
        explicit = self.worker(flag, default)
        self.assertEqual(getattr(omitted, attribute), getattr(explicit, attribute))
        worker = self.worker(flag, changed)
        with override_settings(**{flag: default}):
            self.assertNotEqual(
                getattr(worker, attribute), getattr(explicit, attribute)
            )
            if flag.endswith("INTERVAL"):

                def wait(seconds):
                    self.assertEqual(seconds, 2)
                    worker._stop_event.set()

                with patch.object(worker._flush_event, "wait", side_effect=wait):
                    worker.start_queue_process()
            elif flag.endswith("QUEUE_MAX_SIZE"):
                worker.put_log_data({"api": "/a"})
                self.assertFalse(worker._flush_event.is_set())
                worker.put_log_data({"api": "/b"})
                self.assertTrue(worker._flush_event.is_set())
            elif flag.endswith("QUEUE_MAX_BYTES"):
                for _ in range(100):
                    worker.put_log_data({"api": "/" + "x" * 300})
                self.assertGreater(worker.get_status()["dropped_count"], 0)
                self.assertLessEqual(worker.get_status()["queue_bytes"], 2048)
            elif flag.endswith("DEFAULT_DATABASE"):
                worker.put_log_data({"api": "/a"})
                with (
                    patch(
                        "drf_api_logger.insert_log_into_database.APILogsModel.objects"
                    ) as manager,
                    patch(
                        "drf_api_logger.insert_log_into_database.close_old_connections"
                    ),
                ):
                    worker._start_bulk_insertion()
                manager.using.assert_called_once_with("contract_logs")
            elif flag.endswith("CUSTOM_HANDLER"):
                worker.put_log_data({"api": "/a"})
                self.assertEqual(worker._queue.get_nowait().api, "/transformed/")
            else:
                self.assertTrue(worker.get_status()["recovery_enabled"])
        if flag.endswith("DEFAULT_DATABASE"):
            bad = self.worker(flag, "unconfigured")
            bad.put_log_data({"api": "/a"})
            with patch("drf_api_logger.insert_log_into_database.close_old_connections"):
                bad._start_bulk_insertion()
            self.assertEqual(bad.get_status()["failed_insert_count"], 1)
        else:
            invalid = (
                (0, -1, "bad")
                if flag.endswith(("INTERVAL", "QUEUE_MAX_SIZE", "QUEUE_MAX_BYTES"))
                else (None, 1, "False")
                if flag.endswith("RECOVERY_ENABLED")
                else ("missing.module.function",)
            )
            for value in invalid:
                # Legacy interval/batch validation raises the base Exception type.
                with self.subTest(value=value), self.assertRaises(Exception):  # noqa: B017
                    self.worker(flag, value)
        with patch.object(worker, "_insert_into_data_base"):
            worker._start_bulk_insertion()
        self.assertEqual(worker.get_status()["queue_bytes"], 0)

    def exercise_timedelta(self):
        from drf_api_logger.admin import APILogsAdmin
        from drf_api_logger.models import APILogsModel

        obj = SimpleNamespace(added_on=datetime(2026, 1, 1, tzinfo=timezone.utc))
        flag = "DRF_API_LOGGER_TIMEDELTA"
        for value in (None, 0, "invalid", -90, 90):
            with override_settings(**{flag: value}):
                if value is None:
                    delattr(settings, flag)
                admin = APILogsAdmin(APILogsModel, AdminSite())
            with override_settings(**{flag: 999}):
                expected = obj.added_on + timedelta(
                    minutes=value if type(value) is int else 0
                )
                self.assertEqual(
                    admin.added_on_time(obj), expected.strftime("%d %b %Y %H:%M:%S")
                )
            self.assertEqual(obj.added_on.hour, 0)

    def exercise_window(self):
        self.addCleanup(rules.reset_security_rule_state_for_tests)
        flag = "DRF_API_LOGGER_SECURITY_WINDOW_SECONDS"
        for value, expected in (
            (None, 300),
            (300, 300),
            (1, 1),
            (0, 300),
            (-1, 300),
            (True, 300),
            ("2", 300),
        ):
            with override_settings(**{flag: value}):
                if value is None:
                    delattr(settings, flag)
                rules.reset_security_rule_state_for_tests()
                state = rules.AUTH_FAILURE_STATE
                state.increment("actor", now=100)
            with override_settings(**{flag: 999}):
                self.assertEqual(state.get("actor", now=100 + expected), 1)
                self.assertEqual(state.get("actor", now=100 + expected + 0.01), 0)

    def exercise_mode(self):
        for value in (None, "detect", "block", "", False):
            with override_settings(DRF_API_LOGGER_SECURITY_MODE=value):
                if value is None:
                    delattr(settings, "DRF_API_LOGGER_SECURITY_MODE")
                errors = [
                    e for e in check_configuration(None) if "SECURITY_MODE" in e.msg
                ]
                self.assertEqual(bool(errors), value not in (None, "detect"))
                for protocol in ("wsgi", "asgi"):
                    with self.subTest(protocol=protocol, value=value):
                        f = NativeFixture(
                            self,
                            protocol,
                            {
                                "DRF_API_LOGGER_METRICS_ENABLED": True,
                                "DRF_API_LOGGER_SECURITY_METRICS_ENABLED": True,
                            },
                        )
                        f.request(body=b'{"attack":"<script>example</script>"}')
                        f.stack.close()

    def exercise_endpoint(self, path_option):
        from drf_api_logger.metrics import prometheus, urls

        prometheus.reset_prometheus_recorder_for_tests()
        self.addCleanup(prometheus.reset_prometheus_recorder_for_tests)
        self.addCleanup(importlib.reload, urls)
        flag = "DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_" + (
            "PATH" if path_option else "ENABLED"
        )
        with override_settings(
            ROOT_URLCONF="drf_api_logger.metrics.urls",
            DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_ENABLED=True,
        ):
            client = Client()
            if path_option:
                for value, path in (
                    (None, "metrics/"),
                    ("metrics/", "metrics/"),
                    (" private/test ", "private/test/"),
                    ("", "metrics/"),
                ):
                    with override_settings(**{flag: value}):
                        if value is None:
                            delattr(settings, flag)
                        importlib.reload(urls)
                        clear_url_caches()
                        self.assertEqual(client.get("/" + path).status_code, 200)
                    self.assertEqual(client.get("/" + path).status_code, 200)
            else:
                importlib.reload(urls)
                for value, status in (
                    (None, 404),
                    (False, 404),
                    (True, 200),
                    ("False", 200),
                ):
                    with override_settings(**{flag: value}):
                        if value is None:
                            delattr(settings, flag)
                        response = client.get("/metrics/")
                        self.assertEqual(response.status_code, status)
                        if status == 200:
                            self.assertIn(b"# HELP", response.content)


FLAGS = [
    *WORKER,
    "DRF_API_LOGGER_TIMEDELTA",
    "DRF_API_LOGGER_SECURITY_WINDOW_SECONDS",
    "DRF_API_LOGGER_SECURITY_MODE",
    "DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_ENABLED",
    "DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_PATH",
]


def add_case(flag):
    def test(self):
        if flag in WORKER:
            self.exercise_worker(flag)
        elif flag.endswith("TIMEDELTA"):
            self.exercise_timedelta()
        elif flag.endswith("WINDOW_SECONDS"):
            self.exercise_window()
        elif flag.endswith("SECURITY_MODE"):
            self.exercise_mode()
        else:
            self.exercise_endpoint(flag.endswith("PATH"))
        for protocol in ("wsgi", "asgi"):
            f = NativeFixture(self, protocol, {})
            f.request()
            f.stack.close()

    test.__name__ = "test_" + flag
    test.contract = {
        "framework": "django",
        "protocol": "service",
        "flag": flag,
        "aspect": "default",
        "additional_aspects": [
            "invalid_boundary",
            "lifetime",
            "application_invariants",
        ],
    }
    setattr(ServiceCertification, test.__name__, test)


for _flag in FLAGS:
    add_case(_flag)
