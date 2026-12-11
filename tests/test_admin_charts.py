import csv
import io
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from drf_api_logger.utils import database_log_enabled


@override_settings(DRF_API_LOGGER_DATABASE=True)
class AdminChartDataEndpointTests(TestCase):
    def setUp(self):
        if not database_log_enabled():
            self.skipTest("Database logging is not enabled")

        from drf_api_logger.models import APILogsModel

        self.APILogsModel = APILogsModel
        self.user = User.objects.create_superuser(
            username="admin",
            email="admin@test.com",
            password="password",
        )
        self.client.force_login(self.user)
        now = timezone.now()
        self.APILogsModel.objects.create(
            api="/api/one/",
            headers="{}",
            body="",
            method="GET",
            client_ip_address="127.0.0.1",
            response="{}",
            status_code=200,
            execution_time=0.1,
            added_on=now - timedelta(days=1),
            sql_query_count=3,
        )
        self.APILogsModel.objects.create(
            api="/api/two/",
            headers="{}",
            body="",
            method="POST",
            client_ip_address="127.0.0.1",
            response="{}",
            status_code=500,
            execution_time=0.2,
            added_on=now,
            sql_query_count=11,
        )
        self.APILogsModel.objects.create(
            api="/api/three/",
            headers="{}",
            body="",
            method="GET",
            client_ip_address="127.0.0.1",
            response="{}",
            status_code=500,
            execution_time=0.3,
            added_on=now,
            sql_query_count=None,
        )

    def test_staff_access_requires_log_view_permission(self):
        staff = User.objects.create_user("staff", is_staff=True)
        self.client.force_login(staff)
        log = self.APILogsModel.objects.first()
        log.response = "  =1"
        log.save()
        chart = reverse("admin:drf_api_logger_apilogsmodel_chart_data", args=["api-calls-by-day"])
        change = reverse("admin:drf_api_logger_apilogsmodel_change", args=[log.pk])
        self.assertEqual(self.client.get(chart).status_code, 403)
        self.assertEqual(self.client.get(change, {"export": "1"}).status_code, 403)
        staff.user_permissions.add(Permission.objects.get(
            content_type__app_label="drf_api_logger", codename="view_apilogsmodel"
        ))
        self.assertEqual(self.client.get(chart).status_code, 200)
        response = self.client.get(change, {"export": "1"})
        self.assertEqual(response.status_code, 200)
        row, = csv.DictReader(io.StringIO(response.content.decode()))
        self.assertEqual(row["response"], "'" + log.response)
        log.refresh_from_db()
        self.assertEqual(log.response, "  =1")

    def test_mixed_permission_bulk_export_denies_entire_selection(self):
        listing = reverse("admin:drf_api_logger_apilogsmodel_changelist")
        ids = list(self.APILogsModel.objects.values_list("pk", flat=True))
        def permitted(request, obj=None):
            return obj is None or obj.pk != ids[-1]

        with patch("drf_api_logger.admin.APILogsAdmin.has_view_permission", side_effect=permitted):
            for select_across in ("0", "1"):
                response = self.client.post(listing, {"action": "export_as_csv", "_selected_action": ids,
                                                      "select_across": select_across})
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("Content-Disposition", response)

    def test_single_export_checks_object_permission(self):
        log = self.APILogsModel.objects.first()
        change = reverse("admin:drf_api_logger_apilogsmodel_change", args=[log.pk])
        with patch("drf_api_logger.admin.APILogsAdmin.has_view_permission", return_value=False) as check:
            self.assertEqual(self.client.get(change, {"export": "1"}).status_code, 403)
        self.assertEqual(check.call_args.args[-1], log)

    def test_missing_export_uses_normal_admin_response(self):
        change = reverse("admin:drf_api_logger_apilogsmodel_change", args=[999999])
        self.assertRedirects(self.client.get(change, {"export": "1"}), reverse("admin:index"))

    def test_changelist_does_not_precompute_chart_data(self):
        response = self.client.get(
            reverse("admin:drf_api_logger_apilogsmodel_changelist")
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("analytics", response.context_data)
        self.assertNotIn("status_code_count_keys", response.context_data)
        self.assertNotIn("status_code_count_values", response.context_data)
        self.assertNotIn("sql_distribution", response.context_data)

    def test_api_calls_by_day_chart_data_uses_current_admin_filters(self):
        response = self.client.get(
            reverse(
                "admin:drf_api_logger_apilogsmodel_chart_data",
                args=["api-calls-by-day"],
            ),
            {"method__exact": "GET"},
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["chart"], "api-calls-by-day")
        self.assertEqual(data["label"], "Number of API calls")
        self.assertEqual(sum(item["y"] for item in data["data"]), 2)

    def test_api_calls_by_status_code_chart_data_uses_current_admin_filters(self):
        response = self.client.get(
            reverse(
                "admin:drf_api_logger_apilogsmodel_chart_data",
                args=["api-calls-by-status-code"],
            ),
            {"method__exact": "GET"},
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["chart"], "api-calls-by-status-code")
        self.assertEqual(data["labels"], [200, 500])
        self.assertEqual(data["values"], [1, 1])

    @override_settings(DRF_API_LOGGER_ENABLE_PROFILING=True)
    def test_sql_queries_by_day_chart_data_requires_profiling_and_filters(self):
        response = self.client.get(
            reverse(
                "admin:drf_api_logger_apilogsmodel_chart_data",
                args=["sql-queries-by-day"],
            ),
            {"method__exact": "POST"},
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["chart"], "sql-queries-by-day")
        self.assertEqual(data["label"], "Avg SQL queries per request")
        self.assertEqual(len(data["data"]), 1)
        self.assertEqual(data["data"][0]["y"], 11.0)

    def test_unknown_chart_data_returns_404(self):
        response = self.client.get(
            reverse(
                "admin:drf_api_logger_apilogsmodel_chart_data",
                args=["private-fields"],
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_chart_data_requires_admin_authentication(self):
        self.client.logout()

        response = self.client.get(
            reverse(
                "admin:drf_api_logger_apilogsmodel_chart_data",
                args=["api-calls-by-day"],
            )
        )

        self.assertEqual(response.status_code, 302)
