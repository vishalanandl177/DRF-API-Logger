"""Optional discovery bridge; legacy applications require no new dependency."""
def validate_native(app):
    from django.apps import apps
    from django.conf import settings
    if not apps.is_installed('drf_api_logger') or 'drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware' not in settings.MIDDLEWARE:
        raise ValueError('Configure drf_api_logger in INSTALLED_APPS and APILoggerMiddleware in MIDDLEWARE before creating the Django handler')
    return app
