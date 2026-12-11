"""Use the bundled masking helper, with a fallback for source-only Django imports."""
try:
    from api_logger.masking import key_forms, sensitive as matches_sensitive_key
except ImportError:
    import re

    def key_forms(key):
        text = str(key).strip().replace("-", "_")
        yield text.lower()
        if not text.islower() and not text.isupper():
            yield re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", text).lower()


    def matches_sensitive_key(key, keys):
        return any(
            name in keys or any(k and name.endswith("_" + k) for k in keys)
            for name in key_forms(key)
        )
