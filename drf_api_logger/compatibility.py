"""Optional pure-helper sharing while the core release is still independent.

The root distribution stays installable without an unpublished dependency.
The fallback and shared function have identical semantics and parity tests.
"""
try:
    from api_logger.masking import sensitive as matches_sensitive_key
except ImportError:
    def matches_sensitive_key(key, keys):
        key = str(key).strip().lower().replace('-', '_')
        return key in keys or any(k and key.endswith('_' + k) for k in keys)
