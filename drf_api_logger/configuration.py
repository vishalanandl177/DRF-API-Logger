"""Setup diagnostics for unsupported legacy values, without changing valid defaults."""
import math
from django.conf import settings
from django.core.checks import Error, register

BOOLEAN_SETTINGS = (
    'DRF_API_LOGGER_DATABASE', 'DRF_API_LOGGER_SIGNAL', 'DRF_API_LOGGER_ENABLE_TRACING',
    'DRF_API_LOGGER_ENABLE_CORRELATION', 'DRF_API_LOGGER_ENABLE_LOGGING_CONTEXT',
    'DRF_API_LOGGER_ENABLE_PROFILING', 'DRF_API_LOGGER_PROFILING_SQL_TRACKING',
    'DRF_API_LOGGER_METRICS_ENABLED', 'DRF_API_LOGGER_API_METRICS_ENABLED',
    'DRF_API_LOGGER_SECURITY_METRICS_ENABLED', 'DRF_API_LOGGER_METRICS_PROMETHEUS_ENDPOINT_ENABLED',
    'DRF_LOGGER_RECOVERY_ENABLED',
)


@register()
def check_configuration(app_configs, **kwargs):
    errors = []
    def invalid(name, hint):
        errors.append(Error(name + ' has an unsupported configuration.', hint=hint,
                            id='drf_api_logger.E801'))
    for name in BOOLEAN_SETTINGS:
        if hasattr(settings, name) and type(getattr(settings, name)) is not bool:
            invalid(name, 'Use a Python bool, not a string or number.')
    if getattr(settings, 'DRF_API_LOGGER_SECURITY_MODE', 'detect') != 'detect':
        invalid('DRF_API_LOGGER_SECURITY_MODE', 'Only detect is supported.')
    actor = getattr(settings, 'DRF_API_LOGGER_SECURITY_ACTOR_TRACKING', {})
    if isinstance(actor, dict) and actor.get('strategy', 'hmac_fingerprint') != 'hmac_fingerprint':
        invalid('DRF_API_LOGGER_SECURITY_ACTOR_TRACKING', 'Only hmac_fingerprint is supported.')
    for name, keys in (
        ('DRF_API_LOGGER_SECURITY_ACTOR_TRACKING', {'enabled', 'strategy', 'include_user_id', 'include_ip', 'include_user_agent_family'}),
        ('DRF_API_LOGGER_SECURITY_BODY_INSPECTION', {'enabled', 'max_body_bytes', 'inspect_request_body', 'inspect_response_body'}),
    ):
        value = getattr(settings, name, {})
        if not isinstance(value, dict) or set(value) - keys:
            invalid(name, 'Use only documented mapping keys.')
        elif any(type(item) is not bool for key, item in value.items() if key not in ('strategy', 'max_body_bytes')):
            invalid(name, 'Switches in this mapping must be Python bool values.')
    cap = getattr(settings, 'DRF_LOGGER_QUEUE_MAX_BYTES', None)
    if cap is not None and (type(cap) is not int or cap <= 0):
        invalid('DRF_LOGGER_QUEUE_MAX_BYTES', 'Use None or a positive integer byte budget.')
    for name in ('DRF_API_LOGGER_METRICS_HISTOGRAM_BUCKETS_SECONDS', 'DRF_API_LOGGER_METRICS_SIZE_BUCKETS_BYTES'):
        if not hasattr(settings, name):
            continue
        value = getattr(settings, name)
        good = isinstance(value, (list, tuple)) and bool(value) and all(
            type(v) in (int, float) and math.isfinite(v) and v > 0 for v in value)
        if not good or tuple(value) != tuple(sorted(set(value))):
            invalid(name, 'Use strictly increasing, positive, finite bucket boundaries.')
    policy = getattr(settings, 'DRF_API_LOGGER_POLICY', None)
    if policy is not None:
        from drf_api_logger.policy import MATCH_RULE_KEYS, LoggingPolicyDecision
        decisions = set(LoggingPolicyDecision.__dataclass_fields__)
        matches = {key for keys in MATCH_RULE_KEYS.values() for key in keys} | {'path_prefix'}
        if not isinstance(policy, dict) or set(policy) - {'default', 'rules'}:
            invalid('DRF_API_LOGGER_POLICY', 'Use default and rules only.')
        else:
            default = policy.get('default', {})
            rules = policy.get('rules', [])
            if not isinstance(default, dict) or set(default) - decisions:
                invalid('DRF_API_LOGGER_POLICY', 'Unknown default decision key.')
            if not isinstance(rules, (list, tuple)) or any(
                not isinstance(rule, dict) or set(rule) - (decisions | matches) for rule in rules
            ):
                invalid('DRF_API_LOGGER_POLICY', 'Unknown rule selector or decision key.')
    return errors
