from ipaddress import ip_address, ip_network
import re
from urllib.parse import unquote_plus
from django.conf import settings
from drf_api_logger.compatibility import key_forms, matches_sensitive_key

# Default list of sensitive keys to filter from logs or API data.
SENSITIVE_KEYS = [
    'password',
    'token',
    'access',
    'refresh',
    'authorization',
    'proxy_authorization',
    'cookie',
    'set_cookie',
    'x_api_key',
    'api_key',
    'secret',
    'client_secret',
    'private_key',
    'sessionid',
    'csrfmiddlewaretoken',
]

# Extend the sensitive keys if additional keys are provided in Django settings.
if hasattr(settings, 'DRF_API_LOGGER_EXCLUDE_KEYS'):
    if type(settings.DRF_API_LOGGER_EXCLUDE_KEYS) in (list, tuple):
        SENSITIVE_KEYS.extend(settings.DRF_API_LOGGER_EXCLUDE_KEYS)


FILTERED_VALUE = "***FILTERED***"


def _get_sensitive_keys(extra_sensitive_keys=None):
    keys = list(SENSITIVE_KEYS)
    if hasattr(settings, 'DRF_API_LOGGER_EXCLUDE_KEYS'):
        if type(settings.DRF_API_LOGGER_EXCLUDE_KEYS) in (list, tuple):
            keys.extend(settings.DRF_API_LOGGER_EXCLUDE_KEYS)
    if type(extra_sensitive_keys) in (list, tuple):
        keys.extend(extra_sensitive_keys)
    return {name for key in keys for name in key_forms(key)}


def _is_sensitive_key(key, extra_sensitive_keys=None):
    """Match exact keys or compound names ending in a delimited sensitive key."""
    return matches_sensitive_key(key, _get_sensitive_keys(extra_sensitive_keys))


def get_headers(request=None):
    """
    Extracts and returns HTTP headers from the request object.

    Parameters:
    -----------
    request : HttpRequest
        The Django request object from which headers are extracted.

    Returns:
    --------
    dict
        A dictionary of header keys and values. Only headers starting with 'HTTP_' are included.
        'HTTP_' prefix is removed from the header names.
    """
    regex = re.compile('^HTTP_')
    return dict((regex.sub('', header), value)
                for (header, value) in request.META.items()
                if header.startswith('HTTP_'))


def get_client_ip(request):
    """Use forwarded addresses only behind explicitly trusted proxy networks."""
    if not hasattr(settings, 'DRF_API_LOGGER_TRUSTED_PROXIES'):
        try:
            forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
            return forwarded.split(',')[0] if forwarded else request.META.get('REMOTE_ADDR')
        except Exception:
            return ''
    peer = request.META.get('REMOTE_ADDR')
    if not isinstance(peer, str):
        return ''
    networks = getattr(settings, 'DRF_API_LOGGER_TRUSTED_PROXIES', ())
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if not forwarded or not isinstance(networks, (list, tuple)) or not networks:
        return peer
    try:
        trusted = [ip_network(cidr) for cidr in networks]
        if not any(ip_address(peer) in network for network in trusted):
            return peer
        hops = [ip_address(item.strip()) for item in forwarded.split(',')]
        for hop in reversed(hops):
            if not any(hop in network for network in trusted):
                return str(hop)
    except (ValueError, TypeError):
        pass
    return peer


def is_api_logger_enabled():
    """
    Checks if any form of API logging (signal or database) is enabled.

    Returns:
    --------
    bool
        True if either `DRF_API_LOGGER_DATABASE` or `DRF_API_LOGGER_SIGNAL` is enabled in settings.
    """
    drf_api_logger_database = False
    if hasattr(settings, 'DRF_API_LOGGER_DATABASE'):
        drf_api_logger_database = settings.DRF_API_LOGGER_DATABASE

    drf_api_logger_signal = False
    if hasattr(settings, 'DRF_API_LOGGER_SIGNAL'):
        drf_api_logger_signal = settings.DRF_API_LOGGER_SIGNAL

    return drf_api_logger_database or drf_api_logger_signal


def database_log_enabled():
    """
    Checks if database-based logging is enabled.

    Returns:
    --------
    bool
        True if `DRF_API_LOGGER_DATABASE` is set to True in settings.
    """
    drf_api_logger_database = False
    if hasattr(settings, 'DRF_API_LOGGER_DATABASE'):
        drf_api_logger_database = settings.DRF_API_LOGGER_DATABASE
    return drf_api_logger_database


def profiling_enabled():
    drf_api_logger_profiling = False
    if hasattr(settings, 'DRF_API_LOGGER_ENABLE_PROFILING'):
        drf_api_logger_profiling = settings.DRF_API_LOGGER_ENABLE_PROFILING
    return drf_api_logger_profiling


def mask_sensitive_data(data, mask_api_parameters=False, extra_sensitive_keys=None):
    """
    Masks or removes sensitive data such as passwords or tokens from dictionaries or URL strings.

    Parameters:
    -----------
    data : dict, str, list
        The input data to be cleaned. Can be a dictionary, list of dicts, or URL string.
    mask_api_parameters : bool
        If True, applies masking to query parameters in a string (URL format).
        Otherwise, it recursively filters keys from dictionaries/lists.
    extra_sensitive_keys : list, tuple
        Additional key names to mask for this single call. This does not mutate
        global settings or module-level sensitive keys.

    Returns:
    --------
    dict, str, list
        The sanitized version of the input data, with sensitive values replaced by "***FILTERED***".
    """
    if type(data) not in (dict, list) and not (
        mask_api_parameters and type(data) is str
    ):
        return data
    if type(data) in (dict, list) and not data:
        return data.copy()
    if type(data) is str and '=' not in data:
        return data
    keys = _get_sensitive_keys(extra_sensitive_keys)

    def visit(value):
        if type(value) is dict:
            return {key: FILTERED_VALUE if matches_sensitive_key(key, keys) else visit(child)
                    for key, child in value.items()}
        if type(value) is list:
            return [visit(child) for child in value]
        return value

    if type(data) is not dict:
        # Handle query string case if enabled
        if mask_api_parameters and type(data) is str:
            def replace_param(match):
                separator, key, value = match.groups()
                # Decode names once for matching, without rewriting the URL.
                if matches_sensitive_key(unquote_plus(key), keys):
                    return '{}{}={}'.format(separator, key, FILTERED_VALUE)
                return '{}{}={}'.format(separator, key, value)

            data = re.sub(r'(^|[?&])([^=?&#]+)=([^&#]*)', replace_param, data)

        # If it's a list, sanitize each item recursively
        if type(data) is list:
            data = visit(data)
        return data

    return visit(data)
