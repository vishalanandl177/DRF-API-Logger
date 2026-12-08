"""Regression gates for legacy behavior before universal extraction."""
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase
from drf_api_logger.middleware.api_logger_middleware import APILoggerMiddleware
from drf_api_logger.metrics import settings as metric_settings


class LegacyPrerequisites(SimpleTestCase):
    @override_settings(DRF_API_LOGGER_ENABLE_TRACING=True,
                       DRF_API_LOGGER_TRACING_ID_HEADER_NAME='X-Trace-ID')
    def test_hyphenated_tracing_header(self):
        middleware = APILoggerMiddleware(lambda request: None)
        self.assertEqual(middleware._build_tracing_id({'X_TRACE_ID': 'opaque'}), 'opaque')

    @override_settings(DRF_API_LOGGER_ENABLE_TRACING=False,
                       DRF_API_LOGGER_TRACING_FUNC='missing.module.callback')
    def test_disabled_tracing_does_not_import_callback(self):
        self.assertIsNone(APILoggerMiddleware(lambda request: None)._build_tracing_id({}))

    @override_settings(DRF_API_LOGGER_METRICS_HISTOGRAM_BUCKETS_SECONDS=[],
                       DRF_API_LOGGER_METRICS_SIZE_BUCKETS_BYTES=[2, 1, float('nan')])
    def test_invalid_buckets_have_safe_defaults(self):
        for buckets in (metric_settings.histogram_buckets_seconds(),
                        metric_settings.histogram_buckets_bytes()):
            self.assertTrue(buckets)
            self.assertEqual(tuple(sorted(set(buckets))), buckets)

    @override_settings(DRF_LOGGER_QUEUE_MAX_BYTES=2048)
    def test_opt_in_queue_cap_and_release(self):
        with patch('drf_api_logger.insert_log_into_database.signal.signal'):
            worker = InsertLogIntoDatabase()
        for _ in range(20):
            worker.put_log_data({'api': '/' + 'a' * 200})
        status = worker.get_status()
        self.assertGreater(status['queue_bytes'], 0)
        self.assertLessEqual(status['queue_bytes'], 2048)
        self.assertGreater(status['dropped_count'], 0)
        with patch.object(worker, '_insert_into_data_base'):
            worker._start_bulk_insertion()
        self.assertEqual(worker.get_status()['queue_bytes'], 0)

    @override_settings(DRF_LOGGER_QUEUE_MAX_BYTES=True)
    def test_invalid_cap_rejected(self):
        with self.assertRaises(ValueError):
            InsertLogIntoDatabase()

    def test_queue_errors_do_not_disclose_payload(self):
        with patch('drf_api_logger.insert_log_into_database.signal.signal'):
            worker = InsertLogIntoDatabase()
        with patch('drf_api_logger.insert_log_into_database.APILogsModel',
                   side_effect=ValueError('secret_payload')), patch('builtins.print') as output:
            worker.put_log_data({})
        output.assert_not_called()
