from unittest.mock import patch
from django.test import SimpleTestCase, override_settings
from drf_api_logger.configuration import check_configuration


class ConfigurationContracts(SimpleTestCase):
    def test_default_configuration_valid(self):
        self.assertEqual(check_configuration(None), [])

    def test_buckets_must_remain_finite_and_distinct_as_floats(self):
        from drf_api_logger.metrics import settings as metric_settings

        for setting, getter in (
            ('DRF_API_LOGGER_METRICS_HISTOGRAM_BUCKETS_SECONDS', metric_settings.histogram_buckets_seconds),
            ('DRF_API_LOGGER_METRICS_SIZE_BUCKETS_BYTES', metric_settings.histogram_buckets_bytes),
        ):
            defaults = getter()
            for boundaries in ([10**400], [2**53, 2**53 + 1]):
                with self.subTest(setting=setting, boundaries=boundaries), override_settings(**{setting: boundaries}):
                    self.assertEqual(getter(), defaults)
                    errors = check_configuration(None)
                    self.assertEqual([error.id for error in errors], ['drf_api_logger.E801'])
                    self.assertIn(setting, errors[0].msg)

    def test_unsupported_values_are_reported_without_echoing_values(self):
        cases = {
            'DRF_API_LOGGER_METRICS_ENABLED': 'False',
            'DRF_API_LOGGER_SECURITY_MODE': 'block',
            'DRF_API_LOGGER_SECURITY_ACTOR_TRACKING': {'strategy': 'secret-value'},
            'DRF_API_LOGGER_POLICY': {'rules': [{'methd': 'POST', 'log': False}]},
            'DRF_API_LOGGER_METRICS_HISTOGRAM_BUCKETS_SECONDS': [2, 1],
            'DRF_LOGGER_QUEUE_MAX_BYTES': 0,
            'DRF_LOGGER_RECOVERY_ENABLED': 'False',
        }
        for name, value in cases.items():
            with self.subTest(name=name), override_settings(**{name: value}):
                messages = check_configuration(None)
                self.assertTrue(messages)
                self.assertNotIn('secret-value', str(messages))

    def test_unsupported_mapping_and_policy_keys_name_only_the_setting(self):
        cases = (
            ('DRF_API_LOGGER_SECURITY_BODY_INSPECTION', {'fixture-secret': True}, 'documented mapping keys'),
            ('DRF_API_LOGGER_POLICY', {'fixture-secret': {}}, 'default and rules only'),
            ('DRF_API_LOGGER_POLICY', {'default': {'fixture-secret': True}}, 'Unknown default decision key'),
        )
        for name, value, hint in cases:
            with self.subTest(name=name, hint=hint), override_settings(**{name: value}):
                errors = check_configuration(None)
                self.assertEqual(len(errors), 1)
                self.assertEqual(errors[0].id, 'drf_api_logger.E801')
                self.assertIn(name, errors[0].msg)
                self.assertIn(hint, errors[0].hint)
                self.assertNotIn('fixture-secret', str(errors[0]))

    @override_settings(MIDDLEWARE=[])
    def test_native_discovery_rejects_initialized_handler_without_middleware(self):
        from django.core.handlers.wsgi import WSGIHandler
        from drf_api_logger.universal import validate_native

        with self.assertRaisesMessage(ValueError, 'APILoggerMiddleware'):
            validate_native(WSGIHandler())

    def test_masking_predicate_follows_the_installed_companion(self):
        from importlib.util import find_spec
        from drf_api_logger.compatibility import matches_sensitive_key

        if find_spec('api_logger') is None:
            self.assertEqual(matches_sensitive_key.__module__, 'drf_api_logger.compatibility')
        else:
            from api_logger.masking import sensitive
            self.assertIs(matches_sensitive_key, sensitive)
        self.assertTrue(matches_sensitive_key(' client-access-token ', {'token'}))
        self.assertFalse(matches_sensitive_key('tokenizer', {'token'}))

    @override_settings(DRF_API_LOGGER_METRICS_MAX_LABEL_LENGTH=7,
                       DRF_API_LOGGER_METRICS_PROMETHEUS_NAMESPACE='custom',
                       DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_PATH='internal/metrics',
                       DRF_API_LOGGER_METRICS_SIZE_BUCKETS_BYTES=[10, 100],
                       DRF_API_LOGGER_METRICS_HISTOGRAM_BUCKETS_SECONDS=[.1, 1],
                       DRF_API_LOGGER_SECURITY_WINDOW_SECONDS=17)
    def test_previously_uncovered_getters(self):
        from drf_api_logger.metrics import settings
        self.assertEqual(settings.max_label_length(), 7)
        self.assertEqual(settings.prometheus_namespace(), 'custom')
        self.assertEqual(settings.prometheus_endpoint_path(), 'internal/metrics/')
        self.assertEqual(settings.histogram_buckets_bytes(), (10., 100.))
        self.assertEqual(settings.histogram_buckets_seconds(), (.1, 1.))
        self.assertEqual(settings.security_window_seconds(), 17)

    def test_security_getter_receives_native_arguments(self):
        from drf_api_logger.middleware.api_logger_middleware import APILoggerMiddleware
        seen = []
        def getter(request, **kwargs):
            seen.append(dict(request=request, **kwargs))
            return {'is_sensitive_route': True}
        request, response, error = object(), object(), ValueError()
        with override_settings(DRF_API_LOGGER_SECURITY_CONTEXT_GETTER=getter):
            result = APILoggerMiddleware(lambda r: None)._business_context(request, response, error)
        self.assertEqual(seen, [{'request': request, 'response': response, 'exception': error}])
        self.assertEqual(result, {'is_sensitive_route': True})

    def test_native_django_discovery_no_wrapper_or_new_worker(self):
        try:
            from api_logger import instrument, LoggerConfig
        except ImportError:
            self.skipTest('optional local core is not installed')
        from django.core.handlers.wsgi import WSGIHandler
        from drf_api_logger import apps
        with override_settings(MIDDLEWARE=['drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware']):
            handler = WSGIHandler()
            worker = apps.LOGGER_THREAD
            self.assertIs(instrument(handler), handler)
            self.assertIs(apps.LOGGER_THREAD, worker)
            with self.assertRaises(ValueError):
                instrument(handler, config=LoggerConfig())

    def test_context_tokens_restore_outer_context(self):
        from drf_api_logger.logging_context import push_correlation_context, reset_correlation_context, get_correlation_context
        outer = push_correlation_context({'request_id': 'outer'})
        inner = push_correlation_context({'request_id': 'inner'})
        reset_correlation_context(inner)
        self.assertEqual(get_correlation_context(), {'request_id': 'outer'})
        reset_correlation_context(outer)
