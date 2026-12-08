"""Exercise the unified distribution in a clean Django/DRF installation."""

import argparse
import importlib.metadata
import json
import os
import platform
import runpy
import sys
import uuid
from pathlib import Path
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    import api_logger
    from api_logger import instrument

    import drf_api_logger

    root = Path(__file__).resolve().parents[1]
    actual = Path(drf_api_logger.__file__).resolve().parent
    core = Path(api_logger.__file__).resolve().parent
    distribution = importlib.metadata.distribution("drf-api-logger")
    for directory in (actual, core):
        init = f"{directory.name}/__init__.py"
        assert "site-packages" in directory.parts, directory
        assert any(str(p) == init for p in distribution.files), init
        assert (
            Path(distribution.locate_file(init)).resolve() == directory / "__init__.py"
        )
    assert not {
        "django",
        "rest_framework",
        "flask",
        "fastapi",
        "starlette",
    }.intersection(sys.modules)
    sys.path.insert(0, str(root))
    from verification.provenance import hashes, installed_identity

    before = hashes()

    origins = {
        "drf_api_logger": installed_identity(
            "drf_api_logger", actual, root / "drf_api_logger", before
        ),
        "api_logger": installed_identity(
            "api_logger", core, root / "packages/api-logger/src/api_logger", before
        ),
    }
    matched = all(origin["matches_checkout"] for origin in origins.values())
    assert matched
    from django.conf import settings

    settings.configure(
        SECRET_KEY="fixture",
        ROOT_URLCONF=__name__,
        ALLOWED_HOSTS=["testserver"],
        INSTALLED_APPS=["rest_framework", "drf_api_logger"],
        MIDDLEWARE=[
            "drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware"
        ],
        DRF_API_LOGGER_DATABASE=False,
        DRF_API_LOGGER_SIGNAL=True,
        DRF_API_LOGGER_ENABLE_TRACING=True,
        DRF_API_LOGGER_TRACING_FUNC=None,
        REST_FRAMEWORK={
            "DEFAULT_AUTHENTICATION_CLASSES": [],
            "UNAUTHENTICATED_USER": None,
        },
    )
    import django

    django.setup()
    from django.core.wsgi import get_wsgi_application
    from django.test import Client, override_settings
    from django.urls import path
    from rest_framework.response import Response
    from rest_framework.views import APIView

    from drf_api_logger import API_LOGGER_SIGNAL
    from drf_api_logger.compatibility import matches_sensitive_key

    class Echo(APIView):
        def post(self, request):
            return Response(request.data, status=201)

    globals()["urlpatterns"] = [path("echo/", Echo.as_view())]
    events = []

    def listener(**event):
        events.append(event)

    records = []

    def passed(name):
        records.append(
            {"test_id": "standalone." + name, "outcome": "passed", "subtests": []}
        )

    API_LOGGER_SIGNAL.listen += listener
    try:
        from api_logger.masking import sensitive

        assert matches_sensitive_key is sensitive
        # Older source checkouts can still use the local predicate without api_logger.
        with patch.dict(sys.modules, {"api_logger.masking": None}):
            fallback = runpy.run_path(str(actual / "compatibility.py"))[
                "matches_sensitive_key"
            ]
        for predicate in (matches_sensitive_key, fallback):
            assert predicate(" client-access-token ", {"token"})
            assert predicate("TOKEN", {"token"})
            assert not predicate("tokenizer", {"token"})
        passed("standalone_masking_predicate")
        app = get_wsgi_application()
        assert instrument(app) is app
        response = Client().post(
            "/echo/",
            data='{"password":"fixture-secret"}',
            content_type="application/json",
        )
        assert (
            response.status_code == 201
            and response.json()["password"] == "fixture-secret"
        )
        assert len(events) == 1 and events[0]["body"]["password"] == "***FILTERED***"
        passed("real_drf_response_and_masked_signal")
        assert uuid.UUID(events[0]["tracing_id"]).version == 4
        passed("explicit_null_tracing_default")
        with override_settings(
            DRF_API_LOGGER_POLICY={"rules": [{"status_class": "2xx", "log": False}]}
        ):
            assert (
                Client()
                .post("/echo/", data='{"ok":1}', content_type="application/json")
                .status_code
                == 201
            )
        assert len(events) == 1
        passed("status_policy_without_correlation")
        for filename in (
            "templates/charts_change_list.html",
            "templates/change_form.html",
            "static/drf_api_logger/js/Chart.bundle.min.js",
            "static/drf_api_logger/css/Chart.min.css",
            "migrations/__init__.py",
        ):
            assert (actual / filename).is_file(), filename
        passed("installed_assets_and_migrations")
    finally:
        API_LOGGER_SIGNAL.listen -= listener
    versions = {}
    for name in (
        "Django",
        "djangorestframework",
        "flask",
        "fastapi",
        "starlette",
        "httpx",
        "drf-api-logger",
        "drf-api-logger-core",
    ):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    report = {
        **before,
        "source_unchanged": before == hashes(),
        "environment": os.environ.get("TOX_ENV_NAME", "standalone-native"),
        "suite": "standalone",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "versions": versions,
        "execution_passed": True,
        "installed_runtime": True,
        "runtime_matches_checkout": matched,
        "package_origins": origins,
        "records": records,
        "tests_run": len(records),
        "skips": 0,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"Unified Django installation passed {len(records)} behavioral/artifact checks"
    )


if __name__ == "__main__":
    main()
