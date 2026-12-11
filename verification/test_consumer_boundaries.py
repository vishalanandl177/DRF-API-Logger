"""Local synthetic consumer apps. Run with the Django test runner and tests.test_settings."""

from contextlib import ExitStack
from unittest import TestCase

from django.test import Client, override_settings
from django.urls import path
from rest_framework import authentication, exceptions, permissions
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from api_logger import CallbackSink, LoggerConfig, instrument, shutdown
from drf_api_logger import API_LOGGER_SIGNAL


PROFILES = ("absent", "default", "capture", "excluded")
HEADER = "Bearer fixture-only"
NATIVE = "drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware"


class FixtureUser:
    is_authenticated = True


class FixtureAuthentication(authentication.BaseAuthentication):
    def authenticate(self, request):
        if request.headers.get("Authorization") != HEADER:
            raise exceptions.AuthenticationFailed("denied")
        return FixtureUser(), None

    def authenticate_header(self, request):
        return "Bearer"


@api_view(["POST"])
@authentication_classes([FixtureAuthentication])
@permission_classes([permissions.IsAuthenticated])
def protected(request, item):
    if not request.data.get("label"):
        return Response({"error": "invalid"}, status=400)
    request.session["writes"] = request.session.get("writes", 0) + 1
    return Response({"accepted": True}, status=201)


urlpatterns = [path("private/<int:item>/", protected, name="protected")]


class ConsumerBoundaries(TestCase):
    def exercise(self, send, writes):
        for token, payload, expected, count in (
            ("", {"label": "control"}, 401, 0),
            (HEADER, {}, 400, 0),
            (HEADER, {"label": "control", "accessToken": "fixture-body"}, 201, 1),
        ):
            result = send(token, payload)
            self.assertEqual(result.status_code, expected)
            self.assertEqual(writes(), count)
            body = result.json() if callable(result.json) else result.json
            if expected == 201:
                self.assertEqual(body, {"accepted": True})
            result.close()

    def check_events(self, events, profile, native=False):
        if profile in ("absent", "excluded") or (profile == "default" and native):
            self.assertEqual(events, [])
            return
        self.assertEqual([event["status_code"] for event in events], [401, 400, 201])
        for secret in (HEADER, "fixture-body", "fixture-query"):
            self.assertNotIn(secret, str(events))
        self.assertEqual("control" in str(events), profile == "capture")

    def test_drf(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                events = []
                listener = lambda **event: events.append(event)
                middleware = ["django.contrib.sessions.middleware.SessionMiddleware"]
                if profile != "absent":
                    middleware.append(NATIVE)
                with override_settings(
                    ROOT_URLCONF=__name__, MIDDLEWARE=middleware,
                    SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies",
                    DRF_API_LOGGER_DATABASE=False,
                    DRF_API_LOGGER_SIGNAL=profile in ("capture", "excluded"),
                    DRF_API_LOGGER_SKIP_URL_NAME=["protected"] if profile == "excluded" else [],
                ):
                    API_LOGGER_SIGNAL.listen += listener
                    try:
                        client = Client()
                        self.exercise(
                            lambda token, data: client.post("/private/5/?token=fixture-query", data,
                                content_type="application/json", HTTP_AUTHORIZATION=token),
                            lambda: client.session.get("writes", 0),
                        )
                    finally:
                        API_LOGGER_SIGNAL.listen -= listener
                self.check_events(events, profile, native=True)

    def universal(self, framework, profile):
        from fastapi import FastAPI, Request
        from fastapi.responses import JSONResponse
        from flask import Flask, request
        from starlette.testclient import TestClient

        events, writes = [], []

        def handle(token, data):
            if token != HEADER:
                return {"error": "denied"}, 401
            if not data.get("label"):
                return {"error": "invalid"}, 400
            writes.append(True)
            return {"accepted": True}, 201

        if framework == "flask":
            app = Flask(__name__)

            @app.post("/private/<int:item>/")
            def flask_view(item):
                return handle(request.headers.get("Authorization"), request.get_json())
        else:
            app = FastAPI()

            @app.post("/private/{item}/")
            async def fastapi_view(item: int, request: Request):
                body, status = handle(request.headers.get("Authorization"), await request.json())
                return JSONResponse(body, status_code=status)

        with ExitStack() as stack:
            if profile != "absent":
                capture = profile in ("capture", "excluded")
                config = LoggerConfig(capture_headers=capture, capture_query=capture,
                                      capture_request_body=capture, capture_response_body=capture,
                                      exclude_path_prefixes=("/private/",) if profile == "excluded" else ())
                app = instrument(app, config=config, sink=CallbackSink(events.append))
                stack.callback(shutdown, app)
            client = stack.enter_context(app.test_client() if framework == "flask" else TestClient(app))
            self.exercise(lambda token, data: client.post("/private/5/?token=fixture-query",
                          json=data, headers={"Authorization": token}), lambda: len(writes))
        self.check_events(events, profile)

    def test_universal(self):
        for framework in ("flask", "fastapi"):
            for profile in PROFILES:
                with self.subTest(framework=framework, profile=profile):
                    self.universal(framework, profile)
