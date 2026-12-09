import atexit
import logging
import signal
import time
import sys
import os
from collections import deque
from datetime import date, datetime
from queue import Empty, Queue
from importlib import import_module
from django.conf import settings
from threading import Thread, Event, Lock
from django.db import close_old_connections
from drf_api_logger.metrics.recorder import get_recorder
from drf_api_logger.models import APILogsModel


logger = logging.getLogger(__name__)


class InsertLogIntoDatabase(Thread):
    """
    A background thread that handles asynchronous, batched insertion of API log data
    into the database using Django models. The insertion behavior (such as queue size
    and interval) can be customized via Django settings.
    """

    def __init__(self):
        super().__init__()

        # Event used to gracefully stop the thread
        self._stop_event = Event()
        self._flush_event = Event()
        self._stats_lock = Lock()
        self._pid = os.getpid()
        self._recovery_lock = Lock()
        self._recovery_enabled = getattr(settings, 'DRF_LOGGER_RECOVERY_ENABLED', False)
        if type(self._recovery_enabled) is not bool:
            raise ValueError('DRF_LOGGER_RECOVERY_ENABLED must be bool')
        self._replacement = None
        self._recovery_started = False
        self._supervisor = None
        self._supervisor_retry_at = 0
        self._thread_start_failures = 0
        self._worker_restarts = 0
        self._restart_times = deque()
        self._queue_bytes = 0
        self._byte_limit = getattr(settings, 'DRF_LOGGER_QUEUE_MAX_BYTES', None)
        if self._byte_limit is not None and (type(self._byte_limit) is not int or self._byte_limit <= 0):
            raise ValueError('DRF_LOGGER_QUEUE_MAX_BYTES must be None or a positive integer')
        self._dropped_count = 0
        self._inserted_count = 0
        self._failed_insert_count = 0
        self._atexit_registered = False

        # Determine the default database to use for log insertion
        self.DRF_API_LOGGER_DEFAULT_DATABASE = 'default'
        if hasattr(settings, 'DRF_API_LOGGER_DEFAULT_DATABASE'):
            self.DRF_API_LOGGER_DEFAULT_DATABASE = settings.DRF_API_LOGGER_DEFAULT_DATABASE

        # Set the batch size threshold; default is 50
        self.DRF_LOGGER_QUEUE_MAX_SIZE = 50
        if hasattr(settings, 'DRF_LOGGER_QUEUE_MAX_SIZE'):
            self.DRF_LOGGER_QUEUE_MAX_SIZE = settings.DRF_LOGGER_QUEUE_MAX_SIZE

        if self.DRF_LOGGER_QUEUE_MAX_SIZE < 1:
            raise Exception("""
            DRF API LOGGER EXCEPTION
            Value of DRF_LOGGER_QUEUE_MAX_SIZE must be greater than 0
            """)

        # Set the interval (in seconds) to wait before inserting queued logs into DB
        self.DRF_LOGGER_INTERVAL = 10
        if hasattr(settings, 'DRF_LOGGER_INTERVAL'):
            self.DRF_LOGGER_INTERVAL = settings.DRF_LOGGER_INTERVAL

            if self.DRF_LOGGER_INTERVAL < 1:
                raise Exception("""
                DRF API LOGGER EXCEPTION
                Value of DRF_LOGGER_INTERVAL must be greater than 0
                """)

        self.custom_handler = getattr(settings, 'DRF_API_LOGGER_CUSTOM_HANDLER', None)
        if self.custom_handler:
            self.custom_handler = self._import_custom_handler(self.custom_handler)

        # Keep this unbounded so request threads enqueue quickly. The setting
        # controls bulk insert batch size, not a request-path blocking limit.
        self._queue = Queue()

        # Register signal handlers for clean exit on termination signals
        try:
            signal.signal(signal.SIGINT, self._clean_exit)
            signal.signal(signal.SIGTERM, self._clean_exit)
        except ValueError:
            pass

    def run(self) -> None:
        """
        Entry point for the thread. Starts the queue processing loop.
        """
        if not self._atexit_registered:
            atexit.register(self.shutdown)
            self._atexit_registered = True
        try:
            recorder = get_recorder()
            recorder.increment_worker_restart(self.name or 'insert_log_into_database')
            recorder.set_worker_up(self.name or 'insert_log_into_database', True)
            self._record_queue_metrics(recorder)
        except Exception:
            pass
        if self._recovery_enabled:
            try:
                self.start_queue_process()
            except BaseException:
                # The supervisor detects confirmed exit. Never print sink data.
                pass
        else:
            self.start_queue_process()

    def start(self):
        if not self._recovery_enabled:
            return super().start()
        with self._recovery_lock:
            if self._recovery_started:
                raise RuntimeError('threads can only be started once')
            self._recovery_started = True
        try:
            super().start()
        except (RuntimeError, OSError, MemoryError):
            self._increment_stat('_thread_start_failures')
        self._ensure_supervisor()

    def _ensure_supervisor(self):
        if self._supervisor is not None or time.monotonic() < self._supervisor_retry_at:
            return
        with self._recovery_lock:
            if (self._stop_event.is_set() or self._supervisor is not None
                    or time.monotonic() < self._supervisor_retry_at):
                return
            try:
                thread = Thread(target=self._run_supervisor, name='drf-logger-supervisor', daemon=True)
                thread.start()
                self._supervisor = thread
            except (RuntimeError, OSError, MemoryError):
                self._supervisor_retry_at = time.monotonic() + 1
                self._increment_stat('_thread_start_failures')

    def _run_supervisor(self):
        try:
            self._supervise()
        except BaseException:
            # A future enqueue elects another supervisor without exposing payloads.
            pass
        finally:
            with self._recovery_lock:
                self._supervisor = None
                self._supervisor_retry_at = time.monotonic() + 1

    def _supervise(self):
        while not self._stop_event.wait(.1):
            with self._recovery_lock:
                if self._stop_event.is_set() or self.is_alive():
                    continue
                now = time.monotonic()
                while self._restart_times and now - self._restart_times[0] >= 300:
                    self._restart_times.popleft()
                if len(self._restart_times) >= 3:
                    continue
                self._restart_times.append(now)
                self._worker_restarts += 1
                # Preserve the queue, counters, configuration and callback identity.
                previous = self._replacement
                try:
                    self._replacement = Thread(target=self.run, name=self.name, daemon=True)
                    self._replacement.start()
                except (RuntimeError, OSError, MemoryError):
                    self._replacement = previous
                    self._increment_stat('_thread_start_failures')

    def is_alive(self):
        replacement = getattr(self, '_replacement', None)
        return replacement.is_alive() if replacement is not None else super().is_alive()

    def join(self, timeout=None):
        if self._pid != os.getpid():
            return  # The parent process owns this thread and its locks.
        if not self._recovery_enabled:
            return super().join(timeout)
        with self._recovery_lock:
            replacement = self._replacement
            if replacement is None and self._recovery_started and self.ident is None:
                return  # Initial start failed and no worker has been elected yet.
        return replacement.join(timeout) if replacement is not None else super().join(timeout)

    def _ensure_process(self):
        if self._pid != os.getpid():
            # Never acquire a lock inherited while another parent thread owned it.
            self.__init__()
            self.daemon = True
            self.name = 'insert_log_into_database'
            self.start()

    def put_log_data(self, data):
        """
        Adds a new log entry to the queue.
        If the queue reaches the batch threshold, wakes the background worker.

        Args:
            data (dict): Dictionary containing fields for APILogsModel.
        """
        self._ensure_process()
        if self._recovery_started and self._supervisor is None:
            self._ensure_supervisor()
        if self.custom_handler:
            try:
                data = self.custom_handler(data)
            except Exception:
                self._increment_stat('_dropped_count')
                raise
            if data is None:
                self._increment_stat('_dropped_count')
                try:
                    recorder = get_recorder()
                    recorder.increment_dropped_logs('custom_handler')
                    self._record_queue_metrics(recorder)
                except Exception:
                    pass
                return

        enqueue_start = time.perf_counter()
        reserved = 0
        try:
            if self._byte_limit is not None:
                if any(type(value) not in (str, bytes, int, float, bool, type(None), date, datetime)
                       for value in data.values()):
                    raise ValueError('bounded queue requires scalar serialized model fields')
                # A conservative retained-payload estimate, including object overhead.
                # No second serialization or allocation proportional to string size.
                reserved = 512 + sum(sys.getsizeof(key) + sys.getsizeof(value)
                                     for key, value in data.items())
                with self._stats_lock:
                    if self._queue_bytes + reserved > self._byte_limit:
                        self._dropped_count += 1
                        return
                    self._queue_bytes += reserved
            item = APILogsModel(**data)
            item._logger_queue_bytes = reserved
            self._queue.put_nowait(item)
        except Exception:
            with self._stats_lock:
                self._queue_bytes -= reserved
            self._increment_stat('_dropped_count')
            try:
                recorder = get_recorder()
                recorder.increment_dropped_logs('queue_error')
                self._record_queue_metrics(recorder)
            except Exception:
                pass
            # Never disclose exception messages, which may contain log payloads.
            return
        finally:
            enqueue_duration = time.perf_counter() - enqueue_start

        try:
            recorder = get_recorder()
            recorder.observe_enqueue({'queue_name': 'database'}, enqueue_duration)
            recorder.increment_enqueued_logs('database')
            self._record_queue_metrics(recorder)
        except Exception:
            pass

        # If queue reaches the batch threshold, wake the worker to flush.
        if self._queue.qsize() >= self.DRF_LOGGER_QUEUE_MAX_SIZE:
            self._flush_event.set()

    def start_queue_process(self):
        """
        Runs in a loop (until stopped) and periodically inserts all queued logs
        into the database in bulk, based on the defined interval.
        """
        while not self._stop_event.is_set():
            self._flush_event.wait(self.DRF_LOGGER_INTERVAL)
            self._flush_event.clear()
            self._start_bulk_insertion()

    def _start_bulk_insertion(self):
        """
        Pulls all available items from the queue and inserts them into the database
        using Django's bulk_create method for performance.
        """
        while True:
            bulk_item = []
            while len(bulk_item) < self.DRF_LOGGER_QUEUE_MAX_SIZE:
                try:
                    bulk_item.append(self._queue.get_nowait())
                except Empty:
                    break

            if not bulk_item:
                break
            try:
                self._insert_into_data_base(bulk_item)
            finally:
                with self._stats_lock:
                    self._queue_bytes -= sum(getattr(item, '_logger_queue_bytes', 0)
                                             for item in bulk_item)

    def _insert_into_data_base(self, bulk_item):
        """
        Performs the actual insertion of log items into the database.

        Args:
            bulk_item (list): A list of APILogsModel instances to insert.

        Failed batches are counted and discarded, without retrying or stopping
        the worker. Error reports omit database messages and log payloads.
        """
        flush_start = time.perf_counter()
        try:
            # Background threads run outside Django's request connection cleanup.
            close_old_connections()
            APILogsModel.objects.using(self.DRF_API_LOGGER_DEFAULT_DATABASE).bulk_create(bulk_item)
        except Exception as e:
            self._increment_stat('_failed_insert_count', len(bulk_item))
            try:
                recorder = get_recorder()
                recorder.increment_storage_write_failure('database', e.__class__.__name__)
                recorder.observe_storage_write('database', time.perf_counter() - flush_start)
                self._record_queue_metrics(recorder)
            except Exception:
                pass
            try:
                logger.error(
                    'DRF API LOGGER: discarded %d log records after %s.',
                    len(bulk_item), e.__class__.__name__,
                )
            except Exception:
                # An application logging handler must not terminate this worker.
                pass
        except BaseException:
            # A terminating write may already have committed. Count it once and
            # let the owner handle thread or process exit without replaying it.
            self._increment_stat('_failed_insert_count', len(bulk_item))
            raise
        else:
            self._increment_stat('_inserted_count', len(bulk_item))
            try:
                recorder = get_recorder()
                recorder.increment_processed_logs('database', len(bulk_item))
                recorder.observe_flush('database', time.perf_counter() - flush_start, len(bulk_item))
                recorder.observe_storage_write('database', time.perf_counter() - flush_start)
                self._record_queue_metrics(recorder)
            except Exception:
                pass

    def _import_custom_handler(self, handler_path):
        """
        Import the custom handler function from a given string path.
        """
        module_path, func_name = handler_path.rsplit('.', 1)
        module = import_module(module_path)
        return getattr(module, func_name)

    def _clean_exit(self, signum, frame):
        """
        Signal handler that is called when the process is being terminated (e.g., via SIGINT or SIGTERM).
        It sets the stop event and flushes any remaining logs in the queue to the database.

        Args:
            signum: Signal number received.
            frame: Current stack frame (ignored here).
        """
        self.shutdown()
        raise SystemExit(0)

    def shutdown(self):
        """
        Stop the worker loop and flush any queued logs.
        """
        # Inherited atexit registrations must not flush a parent's records.
        if self._pid != os.getpid():
            return
        with self._recovery_lock:
            self._stop_event.set()
        self._flush_event.set()
        self._start_bulk_insertion()
        try:
            get_recorder().set_worker_up(self.name or 'insert_log_into_database', False)
        except Exception:
            pass

    def get_status(self):
        """
        Return queue and insertion stats for health checks or diagnostics.
        """
        self._ensure_process()
        with self._stats_lock:
            return {
                'recovery_enabled': self._recovery_enabled,
                'worker_restarts': self._worker_restarts,
                'thread_start_failures': self._thread_start_failures,
                'queue_backlog': self._queue.qsize(),
                'queue_bytes': self._queue_bytes,
                'queue_max_bytes': self._byte_limit,
                'batch_size': self.DRF_LOGGER_QUEUE_MAX_SIZE,
                'interval': self.DRF_LOGGER_INTERVAL,
                'dropped_count': self._dropped_count,
                'inserted_count': self._inserted_count,
                'failed_insert_count': self._failed_insert_count,
            }

    def _increment_stat(self, name, amount=1):
        with self._stats_lock:
            setattr(self, name, getattr(self, name) + amount)

    def _record_queue_metrics(self, recorder):
        depth = self._queue.qsize()
        capacity = self.DRF_LOGGER_QUEUE_MAX_SIZE
        recorder.set_queue_depth('database', depth)
        recorder.set_queue_capacity('database', capacity)
        recorder.set_queue_utilization('database', depth / capacity if capacity else 0)
