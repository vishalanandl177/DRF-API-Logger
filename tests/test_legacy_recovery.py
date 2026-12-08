import threading
import time
from unittest.mock import patch
from django.test import SimpleTestCase, override_settings
from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase


class LegacyRecovery(SimpleTestCase):
    def test_status_resets_inherited_locks_before_acquiring_them(self):
        class InheritedLock:
            def __enter__(self):
                raise AssertionError('inherited lock acquired')

            def __exit__(self, *args):
                pass

        with patch('drf_api_logger.insert_log_into_database.signal.signal'):
            worker = InsertLogIntoDatabase()
            worker._pid = -1
            worker._stats_lock = InheritedLock()
            worker._queue_bytes = 500
            with patch.object(InsertLogIntoDatabase, 'start') as start:
                status = worker.get_status()
            self.assertEqual(status['queue_bytes'], 0)
            self.assertEqual(status['queue_backlog'], 0)
            start.assert_called_once()

    @override_settings(DRF_LOGGER_RECOVERY_ENABLED=True)
    def test_confirmed_death_recovers_same_queue_without_replay(self):
        entered = threading.Event()
        calls = []
        with patch('drf_api_logger.insert_log_into_database.signal.signal'):
            worker = InsertLogIntoDatabase()
        def process():
            calls.append(True)
            if len(calls) == 1:
                return
            entered.set()
            worker._stop_event.wait(2)
        worker.start_queue_process = process
        worker.daemon = True
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(worker.is_alive())
            self.assertEqual(worker.get_status()['worker_restarts'], 1)
            self.assertEqual(len(calls), 2)
        finally:
            worker.shutdown()
            worker.join(2)
        self.assertFalse(worker.is_alive())

    def test_recovery_default_off(self):
        with patch('drf_api_logger.insert_log_into_database.signal.signal'):
            worker = InsertLogIntoDatabase()
        self.assertFalse(worker.get_status()['recovery_enabled'])


for _name, _aspect in (
    ("test_confirmed_death_recovers_same_queue_without_replay", "service_behavior"),
    ("test_recovery_default_off", "default"),
):
    getattr(LegacyRecovery, _name).contract = {
        "framework": "django", "protocol": "service",
        "flag": "DRF_LOGGER_RECOVERY_ENABLED", "aspect": _aspect,
    }
