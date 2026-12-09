import atexit
import threading
import time
from unittest.mock import patch
from django.test import SimpleTestCase, override_settings
from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase


class LegacyRecovery(SimpleTestCase):
    @override_settings(DRF_LOGGER_RECOVERY_ENABLED=True)
    def test_next_enqueue_restores_exited_supervisor_without_replacing_live_worker(self):
        with patch('drf_api_logger.insert_log_into_database.signal.signal'):
            worker = InsertLogIntoDatabase()
        worker.daemon = True
        self.addCleanup(atexit.unregister, worker.shutdown)
        worker.custom_handler = lambda record: None
        restarted = threading.Event()

        def supervise():
            restarted.set()
            worker._stop_event.wait(3)
        # Keep the database outside this test. The worker remains alive while
        # the supervisor exits, and only the supervisor should be replaced.
        with patch.object(worker, '_supervise', side_effect=SystemExit('private')):
            try:
                worker.start()
                first = worker._supervisor
                if first is not None:
                    first.join(2)
                self.assertIsNone(worker._supervisor)
                self.assertTrue(worker.is_alive())
                with patch.object(worker, '_supervise', side_effect=supervise):
                    with patch('drf_api_logger.insert_log_into_database.time.monotonic',
                               return_value=worker._supervisor_retry_at + 1):
                        worker.put_log_data({'api': '/later'})
                    self.assertTrue(restarted.wait(2))
                    self.assertTrue(worker._supervisor.is_alive())
                    self.assertEqual(worker.get_status()['worker_restarts'], 0)
            finally:
                worker.shutdown()
                worker.join(2)

    @override_settings(DRF_LOGGER_RECOVERY_ENABLED=True)
    def test_queue_recovers_after_both_startups_and_a_replacement_fail(self):
        with patch('drf_api_logger.insert_log_into_database.signal.signal'):
            worker = InsertLogIntoDatabase()
        worker.daemon = True
        self.addCleanup(atexit.unregister, worker.shutdown)
        processed = threading.Event()
        stored = []

        def write(batch):
            stored.extend(row.api for row in batch)
            if len(stored) == 2:
                processed.set()

        worker.DRF_LOGGER_QUEUE_MAX_SIZE = 1
        worker._insert_into_data_base = write
        real_start = threading.Thread.start
        attempts = []

        def start(thread):
            attempts.append(thread.name)
            if len(attempts) in (1, 2, 4):
                raise RuntimeError("temporary thread shortage")
            real_start(thread)

        with patch.object(threading.Thread, 'start', start):
            try:
                worker.start()
                with self.assertRaises(RuntimeError):
                    worker.start()
                worker.join(0)
                worker.put_log_data({'api': '/first'})
                self.assertEqual(len(attempts), 2)  # startup retries are rate limited
                with patch('drf_api_logger.insert_log_into_database.time.monotonic',
                           return_value=time.monotonic() + 10):
                    worker.put_log_data({'api': '/second'})
                    self.assertTrue(processed.wait(3))
                    worker.shutdown()
                self.assertEqual(stored, ['/first', '/second'])
                self.assertEqual(worker.get_status()['thread_start_failures'], 3)
            finally:
                worker.shutdown()
                if worker.is_alive():
                    worker.join(2)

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
            worker._recovery_lock = InheritedLock()
            worker._queue_bytes = 500
            worker.join(0)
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
