"""Use the bundled masking helper, with a fallback for source-only Django imports."""
try:
    from api_logger.masking import sensitive as matches_sensitive_key
except ImportError:
    def matches_sensitive_key(key, keys):
        key = str(key).strip().lower().replace('-', '_')
        return key in keys or any(k and key.endswith('_' + k) for k in keys)
