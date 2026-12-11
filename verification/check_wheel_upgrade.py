"""Compare two installed wheels using three fresh Python processes and disposable SQLite databases.

Run from the repository root using Python with the development and adapter dependencies:
python verification/check_wheel_upgrade.py path/to/1.5.0.whl path/to/candidate.whl
"""

import csv
import io
import json
import os
from pathlib import Path
from datetime import datetime, timezone
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock


def observe(stage, directory):
    import django
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections
    from django.http import JsonResponse
    from django.test import RequestFactory, override_settings
    from django.urls import path
    import api_logger
    import drf_api_logger

    output = {}
    for module in (api_logger, drf_api_logger):
        assert Path(module.__file__).resolve().is_relative_to(Path(os.environ["WHEEL_ROOT"]))
    settings.configure(
        SECRET_KEY="fixture", ROOT_URLCONF=__name__, USE_TZ=True, ALLOWED_HOSTS=["testserver"],
        DATABASES={name: {"ENGINE": "django.db.backends.sqlite3", "NAME": directory / (name + ".db")}
                   for name in ("default", "logs")},
        INSTALLED_APPS=["django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
                        "django.contrib.messages", "django.contrib.admin", "drf_api_logger"],
        DRF_API_LOGGER_DATABASE=True, DRF_API_LOGGER_SIGNAL=True,
    )
    django.setup()
    from django.contrib import admin
    from drf_api_logger import API_LOGGER_SIGNAL
    from drf_api_logger.middleware.api_logger_middleware import APILoggerMiddleware
    from drf_api_logger.models import APILogsModel

    def respond(request, item=None):
        return JsonResponse({"ok": True})

    global urlpatterns
    urlpatterns = [path("orders/<int:item>/", respond, name="orders")]
    for alias in settings.DATABASES:
        if stage == "baseline":
            call_command("migrate", database=alias, verbosity=0)
        connection = connections[alias]
        with connection.cursor() as cursor:
            cursor.execute("SELECT name, sql FROM sqlite_master ORDER BY name")
            output[alias + "_schema"] = cursor.fetchall()
            cursor.execute("SELECT app, name FROM django_migrations ORDER BY app, name")
            output[alias + "_history"] = cursor.fetchall()
        rows = APILogsModel.objects.using(alias)
        if stage != "rollback":
            rows.create(api="/" + stage, headers="{}", body="{}", method="GET", client_ip_address="127.0.0.1",
                        response="{}", status_code=200, execution_time=0.01, added_on=datetime(2025, 1, 1, tzinfo=timezone.utc))
        assert set(rows.values_list("api", flat=True)) == (
            {"/baseline"} if stage == "baseline" else {"/baseline", "/candidate"})
        request = RequestFactory().get("/")
        request.user = Mock(is_active=True, is_staff=True, is_superuser=True)
        model_admin = admin.site._registry[APILogsModel]
        with override_settings(DRF_API_LOGGER_DEFAULT_DATABASE=alias):
            queryset = model_admin.get_queryset(request)
            assert queryset.db == alias
            exported = model_admin.export_as_csv(request, queryset.filter(api="/baseline"))
            output[alias + "_csv"] = exported.content.decode()
            assert list(csv.DictReader(io.StringIO(output[alias + "_csv"])))[0]["api"] == "/baseline"

    events = []
    def listener(**event):
        events.append(event)
    API_LOGGER_SIGNAL.listen += listener
    try:
        for mode in ("ABSOLUTE", "RAW_URI", "FULL_PATH"):
            with override_settings(DRF_API_LOGGER_PATH_TYPE=mode):
                request = RequestFactory().post("/orders/37/?page=2", data="plain fixture",
                                                content_type="text/plain", HTTP_X_FORWARDED_FOR="192.0.2.1")
                response = APILoggerMiddleware(respond)(request)
                event = events[-1].copy()
                assert event.pop("added_on").tzinfo is not None
                assert event.pop("execution_time") >= 0
                assert event["body"] == "plain fixture" and event["client_ip_address"] == "192.0.2.1"
                output[mode] = (response.status_code, list(response.items()), response.content.decode(), event)
    finally:
        API_LOGGER_SIGNAL.listen -= listener
    fixtures = Path(__file__).resolve().parents[1] / "packages/api-logger/tests"
    sys.path.insert(1, str(fixtures))
    from contract_fixtures import FrameworkFixture
    for framework in ("flask", "fastapi"):
        for capture in (False, True):
            fixture = FrameworkFixture(framework, {
                "capture_headers": capture, "capture_query": capture,
                "capture_request_body": capture, "capture_response_body": capture,
            })
            try:
                response = fixture.request(path="/echo/37?page=2", headers={"X-Request-ID": "fixed"})
                event = fixture.event().copy()
                assert isinstance(event.pop("timestamp"), str)
                for key in ("duration_seconds", "response_start_seconds"):
                    assert event.pop(key) >= 0
                output[f"{framework}-{capture}"] = (
                    response.status_code, list(response.headers.items()), event
                )
            finally:
                fixture.finish()
    return output


def compare(wheels):
    script = Path(__file__).resolve()
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        roots = []
        for idx, wheel in enumerate(wheels):
            root = directory / str(idx)
            subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
                            "--target", str(root), str(wheel.resolve())], check=True)
            roots.append(root)
        baseline = None
        for stage, root in zip(("baseline", "candidate", "rollback"), (*roots, roots[0])):
            env = dict(os.environ, WHEEL_ROOT=str(root), RUN_MAIN="false")
            raw = subprocess.check_output([sys.executable, "-I", str(script), "--observe", stage, tmp],
                                          cwd=tmp, env=env)
            observation = json.loads(raw)
            if baseline is None:
                baseline = observation
            else:
                assert observation == baseline, [key for key in baseline if observation[key] != baseline[key]]
        print("Two databases, migration history, ordinary CSV, HTTP responses and signal outputs matched.")


if __name__ == "__main__":
    if sys.argv[1] == "--observe":
        sys.path.insert(0, os.environ["WHEEL_ROOT"])
        print(json.dumps(observe(sys.argv[2], Path(sys.argv[3]))))
    else:
        if len(sys.argv) != 3:
            raise SystemExit(__doc__)
        compare([Path(arg) for arg in sys.argv[1:]])
