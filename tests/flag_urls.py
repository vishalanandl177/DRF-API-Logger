"""DRF routes used only by configuration contract tests."""

from django.db import connection
from django.http import HttpResponse
from django.urls import include, path
from rest_framework.response import Response
from rest_framework.views import APIView

from drf_api_logger.logging_context import get_correlation_context

observed_contexts = []


class Echo(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        observed_contexts.append(get_correlation_context())
        if request.query_params.get("sql"):
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        return Response(request.data, status=201)


def text_response(request):
    return HttpResponse("visible", content_type="text/plain", status=201)


urlpatterns = [
    path("echo/", Echo.as_view(), name="echo"),
    path("text/", text_response, name="text"),
    path(
        "nested/",
        include(
            ([path("echo/", Echo.as_view(), name="echo")], "contract"),
            namespace="contract",
        ),
    ),
]
