"""Regression coverage for credential leakage (#133) and worker failure (#135)."""

import atexit
import json
import signal
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.db import DatabaseError, IntegrityError, OperationalError
from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from drf_api_logger import API_LOGGER_SIGNAL
from drf_api_logger.insert_log_into_database import InsertLogIntoDatabase
from drf_api_logger.middleware.api_logger_middleware import APILoggerMiddleware
from drf_api_logger.models import APILogsModel
from drf_api_logger.utils import FILTERED_VALUE, mask_sensitive_data


def transform_log(data):
    return {**data, 'api': '/transformed/'}


class CredentialMaskingTests(SimpleTestCase):
    def test_compound_credentials_and_nested_values(self):
        keys = (
            'accessToken', 'clientSecret', 'tenantAPIKey', 'access_token', 'refresh_token', 'id_token', 'auth_token',
            'user_password', 'X-Auth-Token', 'CLIENT-SECRET', ' tenant_api_key ',
        )
        data = {'nested': [{key: 'credential-canary' for key in keys}]}
        result = mask_sensitive_data(data)
        self.assertEqual(result['nested'][0], dict.fromkeys(keys, FILTERED_VALUE))
        self.assertIn('credential-canary', str(data))

    @override_settings(DRF_API_LOGGER_EXCLUDE_KEYS=['key', 'account_id', ''])
    def test_custom_and_policy_keys_respect_boundaries(self):
        data = {
            'key': 'secret', 'tenant-key': 'secret', 'tenant_account_id': 'secret',
            'user_session': 'secret', 'monkey': 'visible', 'token_type': 'Bearer',
            'accessibility': 'visible', 'session_count': 3, 'safe_': 'visible',
        }
        result = mask_sensitive_data(data, extra_sensitive_keys=('session', ''))
        for key in ('key', 'tenant-key', 'tenant_account_id', 'user_session'):
            self.assertEqual(result[key], FILTERED_VALUE, key)
        for key in ('monkey', 'token_type', 'accessibility', 'session_count', 'safe_'):
            self.assertEqual(result[key], data[key], key)
        self.assertEqual(mask_sensitive_data({'user_session': 'visible'}),
                         {'user_session': 'visible'})

    def test_encoded_duplicate_and_empty_query_values_preserve_url(self):
        url = (
            'https://example.invalid/callback?access_%74oken=first'
            '&ACCESS%2DTOKEN=second&refresh_token=&%70assword=third'
            '&state=a%2Bb+c&flag&token_type=Bearer#section'
        )
        expected = (
            'https://example.invalid/callback?access_%74oken=***FILTERED***'
            '&ACCESS%2DTOKEN=***FILTERED***&refresh_token=***FILTERED***'
            '&%70assword=***FILTERED***&state=a%2Bb+c&flag&token_type=Bearer#section'
        )
        self.assertEqual(mask_sensitive_data(url, mask_api_parameters=True), expected)

    def test_query_names_are_decoded_once_only(self):
        query = 'access_%2574oken=visible&user+key=secret&bad%ZZ=value'
        self.assertEqual(
            mask_sensitive_data(query, mask_api_parameters=True,
                                extra_sensitive_keys=['user key']),
            'access_%2574oken=visible&user+key=***FILTERED***&bad%ZZ=value',
        )
        # Percent encoding is a URL convention, not a JSON/header key convention.
        self.assertEqual(mask_sensitive_data({'access_%74oken': 'visible'}),
                         {'access_%74oken': 'visible'})


@override_settings(DRF_API_LOGGER_DATABASE=True, DRF_API_LOGGER_SIGNAL=True)
class MiddlewareCredentialTests(TestCase):
    def test_oversized_body_is_left_for_the_application(self):
        request = RequestFactory().post('/', data='{"ok":true}', content_type='application/json')
        middleware = APILoggerMiddleware(lambda request: JsonResponse({}))
        middleware.DRF_API_LOGGER_MAX_REQUEST_BODY_SIZE = 4
        self.assertIn('truncated', middleware._get_request_data(request))
        self.assertFalse(request._read_started)
        self.assertEqual(request.body, b'{"ok":true}')

    def test_stream_size_preserves_position_and_unknown_stream_is_untouched(self):
        from io import BytesIO
        stream = BytesIO(b'0123456789')
        stream.seek(3)
        self.assertEqual(APILoggerMiddleware._capture_size(SimpleNamespace(_stream=stream)), 10)
        self.assertEqual(stream.tell(), 3)
        request = SimpleNamespace(META={'CONTENT_TYPE': 'application/json'}, _stream=object())
        middleware = APILoggerMiddleware(lambda req: JsonResponse({}))
        self.assertEqual(middleware._get_request_data(request), '')

    @patch('drf_api_logger.apps.LOGGER_THREAD')
    @override_settings(DRF_API_LOGGER_STRUCTURED_ONLY=True)
    def test_form_and_xml_values_stay_out_of_database_and_signal(self, queue):
        events = []
        def listener(**event):
            events.append(event)
        API_LOGGER_SIGNAL.listen += listener
        try:
            middleware = APILoggerMiddleware(lambda request: JsonResponse({'ok': True}))
            for content_type, body in (('application/x-www-form-urlencoded', 'password=fixture'),
                                       ('application/xml', '<password>fixture</password>')):
                request = RequestFactory().post('/', data=body, content_type=content_type)
                self.assertEqual(middleware(request).status_code, 200)
                self.assertEqual(events[-1]['body'], '')
                self.assertEqual(queue.put_log_data.call_args.kwargs['data']['body'], '')
                self.assertEqual(request.body, body.encode())
        finally:
            API_LOGGER_SIGNAL.listen -= listener

    @override_settings(DRF_API_LOGGER_PATH_TYPE="ROUTE_TEMPLATE")
    def test_missing_route_and_failed_policy_hide_path_values(self):
        middleware = APILoggerMiddleware(lambda request: JsonResponse({}))
        request = RequestFactory().get('/reset/path-canary/?code=query-canary')
        for match, expected in ((None, '/[unresolved]'), (SimpleNamespace(route='reset/<code>/'), '/reset/<code>/')):
            with self.subTest(route=expected):
                self.assertEqual(middleware._policy_api(SimpleNamespace(policy_error=True), request, match), expected)
                api = middleware._policy_api(SimpleNamespace(policy_error=False), request, match)
                self.assertNotIn('path-canary', api)
                self.assertIn(expected, api)

    @patch('drf_api_logger.middleware.api_logger_middleware.resolve')
    @patch('drf_api_logger.apps.LOGGER_THREAD')
    def test_credentials_are_masked_before_signal_and_persistence(self, queue, resolve):
        resolve.return_value.namespace = None
        resolve.return_value.app_name = None
        resolve.return_value.url_name = 'credential_probe'
        resolve.return_value.route = 'api/probe/<str:code>/'
        events = []

        def listener(**data):
            events.append(data)

        def response(request):
            return JsonResponse({'nested': [{'id_token': 'response-canary'}]})

        resolve.return_value.func = response
        API_LOGGER_SIGNAL.listen += listener

        def remove_listener():
            API_LOGGER_SIGNAL.listen -= listener

        self.addCleanup(remove_listener)
        for path_type in ('ABSOLUTE', 'FULL_PATH', 'RAW_URI', 'ROUTE_TEMPLATE'):
            with self.subTest(path_type=path_type), override_settings(
                DRF_API_LOGGER_PATH_TYPE=path_type,
                DRF_API_LOGGER_POLICY={'rules': [
                    {'url_name': 'credential_probe', 'mask_keys': ['account_id']},
                ]},
            ):
                request = RequestFactory().post(
                    ('/api/probe/path-canary/' if path_type == 'ROUTE_TEMPLATE' else '/api/probe/') + '?access_%74oken=url-canary&state=visible',
                    data=json.dumps({'nested': [{'refreshToken': 'body-canary'}],
                                     'tenant_account_id': 'policy-canary'}),
                    content_type='application/json',
                    HTTP_X_AUTH_TOKEN='header-canary',
                )
                result = APILoggerMiddleware(response)(request)
                self.assertEqual(result.status_code, 200)
                self.assertIn('response-canary', result.content.decode())
                self.assertEqual(events[-1]['body']['tenant_account_id'], FILTERED_VALUE)
                payload = queue.put_log_data.call_args.kwargs['data']
                row = APILogsModel.objects.create(**payload)
                row.refresh_from_db()
                for key in ('api', 'headers', 'body', 'response'):
                    self.assertNotIn('-canary', str(events[-1][key]), key)
                    self.assertNotIn('-canary', getattr(row, key), key)
                    self.assertIn(FILTERED_VALUE, getattr(row, key), key)
                self.assertIn('state=visible', row.api)

    @patch('drf_api_logger.apps.LOGGER_THREAD')
    async def test_async_middleware_masks_credentials_in_both_outputs(self, queue):
        events = []

        def listener(**data):
            events.append(data)

        async def response(request):
            return JsonResponse({'id_token': 'response-canary'})

        API_LOGGER_SIGNAL.listen += listener
        try:
            request = RequestFactory().post(
                '/api/test/?refresh_%74oken=url-canary',
                data=json.dumps({'access_token': 'body-canary'}),
                content_type='application/json', HTTP_X_AUTH_TOKEN='header-canary',
            )
            result = await APILoggerMiddleware(response)(request)
        finally:
            API_LOGGER_SIGNAL.listen -= listener
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(events), 1)
        payload = queue.put_log_data.call_args.kwargs['data']
        for key in ('api', 'headers', 'body', 'response'):
            self.assertNotIn('-canary', str(events[0][key]))
            self.assertNotIn('-canary', payload[key])
            self.assertIn(FILTERED_VALUE, payload[key])


class WorkerRecoveryTests(SimpleTestCase):
    @patch('drf_api_logger.insert_log_into_database.APILogsModel.objects.using')
    def test_interrupted_write_releases_budget_and_counts_uncertain_batch(self, using):
        with override_settings(DRF_LOGGER_QUEUE_MAX_BYTES=65536, DRF_LOGGER_QUEUE_MAX_SIZE=1):
            worker = InsertLogIntoDatabase()
        using.return_value.bulk_create.side_effect = [SystemExit(), None]
        for url in ('/interrupted', '/later'):
            worker.put_log_data({'api': url})
        with self.assertRaises(SystemExit):
            worker._start_bulk_insertion()
        worker._start_bulk_insertion()
        self.assertEqual(worker.get_status()['failed_insert_count'], 1)
        self.assertEqual(worker.get_status()['inserted_count'], 1)
        self.assertEqual(worker.get_status()['queue_bytes'], 0)
        self.assertEqual(using.return_value.bulk_create.call_count, 2)

    def test_custom_handler_failure_is_counted_and_next_record_is_admitted(self):
        worker = InsertLogIntoDatabase()
        worker.custom_handler = Mock(side_effect=[ValueError('private'), {'api': '/ok'}])
        with self.assertRaises(ValueError):  # Direct caller retains its existing exception.
            worker.put_log_data({'api': '/first'})
        worker.put_log_data({'api': '/ok'})
        self.assertEqual(worker.get_status()['dropped_count'], 1)
        self.assertEqual(worker.get_status()['queue_backlog'], 1)

    def setUp(self):
        # These tests own their workers and never replace process signal handlers.
        self.signal_patch = patch('drf_api_logger.insert_log_into_database.signal.signal')
        self.signal_patch.start()
        self.addCleanup(self.signal_patch.stop)
        self.recorder = Mock()
        recorder_patch = patch('drf_api_logger.insert_log_into_database.get_recorder',
                               return_value=self.recorder)
        recorder_patch.start()
        self.addCleanup(recorder_patch.stop)
        cleanup_patch = patch('drf_api_logger.insert_log_into_database.close_old_connections')
        self.close_old_connections = cleanup_patch.start()
        self.addCleanup(cleanup_patch.stop)

    @override_settings(DRF_LOGGER_QUEUE_MAX_SIZE=1,
                       DRF_API_LOGGER_DEFAULT_DATABASE='logs_db')
    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_real_worker_recovers_after_repeated_database_errors(self, model):
        worker = InsertLogIntoDatabase()
        worker.daemon = True
        completed = threading.Event()
        crashes = []
        original_increment = worker._increment_stat

        def increment(name, amount=1):
            original_increment(name, amount)
            if name == '_inserted_count':
                completed.set()

        model.objects.using.return_value.bulk_create.side_effect = [
            OperationalError('private-canary'), DatabaseError('private-canary'), None,
        ]
        # Synchronize after the success counter changes, not inside bulk_create.
        with patch.object(worker, '_increment_stat', side_effect=increment), \
                patch('threading.excepthook', side_effect=crashes.append), \
                self.assertLogs('drf_api_logger.insert_log_into_database', level='ERROR') as logs:
            worker.start()
            try:
                for _ in range(3):
                    worker.put_log_data({'api': '/probe/'})
                self.assertTrue(completed.wait(3), 'Worker failed to process a later batch')
                self.assertTrue(worker.is_alive())
                self.assertEqual(worker.get_status()['failed_insert_count'], 2)
                self.assertEqual(worker.get_status()['inserted_count'], 1)
                self.assertEqual(worker.get_status()['queue_backlog'], 0)
            finally:
                worker.shutdown()
                worker.join(3)
                atexit.unregister(worker.shutdown)
            self.assertFalse(worker.is_alive())
            self.assertEqual(crashes, [], 'Uncaught worker exceptions must fail the test')
        model.objects.using.assert_called_with('logs_db')
        self.assertEqual(model.objects.using.return_value.bulk_create.call_count, 3)
        self.assertNotIn('private-canary', str(logs.output))
        self.recorder.increment_storage_write_failure.assert_any_call('database', 'OperationalError')
        self.recorder.increment_storage_write_failure.assert_any_call('database', 'DatabaseError')

    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_failure_reporting_never_exposes_database_details(self, model):
        for error_type in (OperationalError, IntegrityError, ValueError):
            with self.subTest(error_type=error_type):
                worker = InsertLogIntoDatabase()
                model.objects.using.return_value.bulk_create.side_effect = error_type(
                    'INSERT private-canary\npassword=secret'
                )
                with self.assertLogs('drf_api_logger.insert_log_into_database', level='ERROR') as logs:
                    worker._insert_into_data_base([Mock(), Mock()])
                self.assertEqual(worker.get_status()['failed_insert_count'], 2)
                self.assertIn(error_type.__name__, logs.output[0])
                self.assertIn('2', logs.output[0])
                self.assertNotIn('private-canary', str(logs.output))
                self.assertIsNone(logs.records[0].exc_info)

    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_shutdown_discards_failed_batch_and_flushes_next(self, model):
        with override_settings(DRF_LOGGER_QUEUE_MAX_SIZE=1):
            worker = InsertLogIntoDatabase()
        model.objects.using.return_value.bulk_create.side_effect = [OperationalError(), None]
        worker.put_log_data({'api': '/failed/'})
        worker.put_log_data({'api': '/success/'})
        with self.assertLogs('drf_api_logger.insert_log_into_database', level='ERROR'):
            worker.shutdown()
        self.assertEqual(worker.get_status()['failed_insert_count'], 1)
        self.assertEqual(worker.get_status()['inserted_count'], 1)
        self.assertEqual(worker.get_status()['queue_backlog'], 0)
        self.assertTrue(worker._stop_event.is_set())

    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_bad_metrics_do_not_prevent_failure_handling(self, model):
        self.recorder.increment_storage_write_failure.side_effect = RuntimeError('metrics down')
        model.objects.using.return_value.bulk_create.side_effect = OperationalError()
        worker = InsertLogIntoDatabase()
        with self.assertLogs('drf_api_logger.insert_log_into_database', level='ERROR'):
            worker._insert_into_data_base([Mock()])
        self.assertEqual(worker.get_status()['failed_insert_count'], 1)

    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_connection_cleanup_precedes_each_write_and_recovers_from_failure(self, model):
        operations = []

        def cleanup():
            operations.append('cleanup')
            if len(operations) == 1:
                raise OperationalError('connection-canary')

        self.close_old_connections.side_effect = cleanup
        model.objects.using.return_value.bulk_create.side_effect = lambda batch: operations.append('write')
        worker = InsertLogIntoDatabase()
        with self.assertLogs('drf_api_logger.insert_log_into_database', level='ERROR'):
            worker._insert_into_data_base([Mock()])
        worker._insert_into_data_base([Mock()])
        self.assertEqual(operations, ['cleanup', 'cleanup', 'write'])
        self.assertEqual(worker.get_status()['failed_insert_count'], 1)
        self.assertEqual(worker.get_status()['inserted_count'], 1)

    @patch('drf_api_logger.insert_log_into_database.logger')
    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_broken_log_handler_does_not_stop_later_inserts(self, model, logger):
        logger.error.side_effect = RuntimeError('handler unavailable')
        model.objects.using.return_value.bulk_create.side_effect = [OperationalError(), None]
        worker = InsertLogIntoDatabase()
        worker._insert_into_data_base([Mock()])
        worker._insert_into_data_base([Mock()])
        self.assertEqual(worker.get_status()['failed_insert_count'], 1)
        self.assertEqual(worker.get_status()['inserted_count'], 1)

    @override_settings(DRF_API_LOGGER_CUSTOM_HANDLER='tests.test_logging_regressions.transform_log')
    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_configured_custom_handler_transforms_before_queueing(self, model):
        worker = InsertLogIntoDatabase()
        original = {'api': '/original/'}
        worker.put_log_data(original)
        model.assert_called_once_with(api='/transformed/')
        self.assertEqual(original['api'], '/original/')
        self.assertEqual(worker.get_status()['queue_backlog'], 1)

    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_unavailable_metrics_do_not_stop_enqueue_drop_insert_or_shutdown(self, model):
        with patch('drf_api_logger.insert_log_into_database.get_recorder',
                   side_effect=RuntimeError('metrics unavailable')):
            worker = InsertLogIntoDatabase()
            worker.put_log_data({'api': '/kept/'})
            worker.custom_handler = lambda data: None
            worker.put_log_data({'api': '/dropped/'})
            worker.shutdown()
        self.assertEqual(worker.get_status()['dropped_count'], 1)
        self.assertEqual(worker.get_status()['inserted_count'], 1)
        self.assertEqual(worker.get_status()['failed_insert_count'], 0)
        self.assertEqual(worker.get_status()['queue_backlog'], 0)

    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_invalid_record_is_dropped_even_if_metrics_fail(self, model):
        for metrics_fail in (False, True):
            with self.subTest(metrics_fail=metrics_fail), patch('builtins.print'):
                worker = InsertLogIntoDatabase()
                model.side_effect = TypeError('invalid field')
                self.recorder.increment_dropped_logs.side_effect = (
                    RuntimeError('metrics unavailable') if metrics_fail else None
                )
                worker.put_log_data({'unknown_field': 'invalid'})
                self.assertEqual(worker.get_status()['dropped_count'], 1)
                self.assertEqual(worker.get_status()['queue_backlog'], 0)

    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_worker_start_metrics_failure_does_not_prevent_flush(self, model):
        worker = InsertLogIntoDatabase()
        worker.put_log_data({'api': '/probe/'})
        self.recorder.increment_worker_restart.side_effect = RuntimeError('metrics unavailable')
        # Stop at the first wait so this exercises run() without waiting for time.
        worker._flush_event.wait = Mock(side_effect=lambda timeout: worker._stop_event.set())
        try:
            worker.run()
        finally:
            atexit.unregister(worker.shutdown)
        self.assertEqual(worker.get_status()['inserted_count'], 1)
        self.assertEqual(worker.get_status()['queue_backlog'], 0)

    @patch('drf_api_logger.insert_log_into_database.APILogsModel')
    def test_termination_signal_flushes_and_exits_cleanly(self, model):
        worker = InsertLogIntoDatabase()
        worker.put_log_data({'api': '/probe/'})
        with self.assertRaises(SystemExit) as result:
            worker._clean_exit(signal.SIGTERM, None)
        self.assertEqual(result.exception.code, 0)
        self.assertTrue(worker._stop_event.is_set())
        self.assertEqual(worker.get_status()['inserted_count'], 1)
