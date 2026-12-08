"""Remaining compatibility and recovery boundaries, without wall-clock races."""

from collections import deque
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase
from drf_api_logger.logging_context import (
    get_correlation_context,
    push_correlation_context,
    reset_correlation_context,
)
from drf_api_logger.metrics import settings as metrics_settings
from drf_api_logger.utils import _is_sensitive_key


class CertificationBoundaries(SimpleTestCase):
    def worker(self):
        with patch("drf_api_logger.insert_log_into_database.signal.signal"):
            return InsertLogIntoDatabase()

    @override_settings(DRF_LOGGER_RECOVERY_ENABLED=True)
    def test_recoverable_worker_exit_does_not_expose_callback_error(self):
        worker = self.worker()
        with (
            patch.object(
                worker, "start_queue_process", side_effect=SystemExit("private")
            ),
            patch("drf_api_logger.insert_log_into_database.atexit.register"),
            patch("drf_api_logger.insert_log_into_database.get_recorder"),
        ):
            worker.run()
        self.assertEqual(worker.get_status()["worker_restarts"], 0)
        self.assertEqual(worker.get_status()["queue_backlog"], 0)

    def test_supervisor_never_duplicates_a_live_worker(self):
        worker = self.worker()
        worker._stop_event = Mock()
        worker._stop_event.wait.side_effect = [False, True]
        worker._stop_event.is_set.return_value = False
        with (
            patch.object(worker, "is_alive", return_value=True),
            patch("drf_api_logger.insert_log_into_database.Thread") as replacement,
        ):
            worker._supervise()
        replacement.assert_not_called()

    def test_restart_window_caps_failures_and_allows_expired_attempts(self):
        for history, expected in (([2, 3, 4], False), ([0, 3, 4], True)):
            with self.subTest(history=history):
                worker = self.worker()
                worker._restart_times = deque(history)
                worker._stop_event = Mock()
                worker._stop_event.wait.side_effect = [False, True]
                worker._stop_event.is_set.return_value = False
                with (
                    patch.object(worker, "is_alive", return_value=False),
                    patch(
                        "drf_api_logger.insert_log_into_database.time.monotonic",
                        return_value=301,
                    ),
                    patch(
                        "drf_api_logger.insert_log_into_database.Thread"
                    ) as replacement,
                ):
                    worker._supervise()
                self.assertEqual(replacement.called, expected)
                self.assertEqual(worker._worker_restarts, int(expected))
                if expected:
                    replacement.return_value.start.assert_called_once()

    @override_settings(DRF_LOGGER_QUEUE_MAX_BYTES=4096)
    def test_bounded_queue_rejects_unserialized_payload_without_retention(self):
        worker = self.worker()
        worker.put_log_data({"body": {"password": "private"}})
        status = worker.get_status()
        self.assertEqual(status["dropped_count"], 1)
        self.assertEqual(status["queue_bytes"], 0)
        self.assertEqual(status["queue_backlog"], 0)

    def test_inherited_exit_hook_does_not_touch_parent_queue(self):
        worker = self.worker()
        worker._pid = -1
        with patch.object(worker, "_start_bulk_insertion") as flush:
            worker.shutdown()
        flush.assert_not_called()
        self.assertFalse(worker._stop_event.is_set())

    def test_invalid_nested_context_restores_its_parent(self):
        parent = push_correlation_context({"request_id": "parent"})
        try:
            token = push_correlation_context([("request_id", "invalid")])
            try:
                self.assertEqual(get_correlation_context(), {})
            finally:
                reset_correlation_context(token)
            self.assertEqual(get_correlation_context(), {"request_id": "parent"})
        finally:
            reset_correlation_context(parent)

    @override_settings(
        DRF_API_LOGGER_METRICS_GROUPS="invalid",
        DRF_API_LOGGER_METRICS_LABELS="invalid",
        DRF_API_LOGGER_SECURITY_MODE="enforce",
    )
    def test_invalid_metric_containers_and_detect_only_mode(self):
        self.assertEqual(
            metrics_settings.metrics_groups(), metrics_settings.DEFAULT_METRICS_GROUPS
        )
        self.assertEqual(metrics_settings.unsafe_metric_label_keys(), ())
        self.assertEqual(metrics_settings.security_mode(), "detect")

    def test_legacy_sensitive_key_helper_preserves_delimiter_boundaries(self):
        for key in ("TOKEN", "access-token", "tenant-password", "tenant-account"):
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_key(key, ["account"]))
        for key in ("monkey", "token_type", "accessibility"):
            with self.subTest(key=key):
                self.assertFalse(_is_sensitive_key(key))
