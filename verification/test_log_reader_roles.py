"""Django log-reader role matrix for the hardened build."""
from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from drf_api_logger.models import APILogsModel


class LogReaderRoles(TestCase):
    def test_admin_read_surfaces(self):
        log = APILogsModel.objects.create(
            api="/fixture/", headers="{}", body="{}", method="GET", client_ip_address="127.0.0.1",
            response="fixture-view-control", status_code=200, execution_time=0.01, added_on=timezone.now(),
        )
        listing = reverse("admin:drf_api_logger_apilogsmodel_changelist")
        detail = reverse("admin:drf_api_logger_apilogsmodel_change", args=[log.pk])
        chart = reverse("admin:drf_api_logger_apilogsmodel_chart_data", args=["api-calls-by-day"])
        for role, status in (("anonymous", 302), ("user", 302), ("staff", 403), ("reader", 200)):
            self.client.logout()
            if role != "anonymous":
                user = User.objects.create_user(role, is_staff=role in ("staff", "reader"))
                if role == "reader":
                    user.user_permissions.add(Permission.objects.get(
                        content_type__app_label="drf_api_logger", codename="view_apilogsmodel"))
                self.client.force_login(user)
            for surface, response in (
                ("list", self.client.get(listing)), ("detail", self.client.get(detail)),
                ("chart", self.client.get(chart)), ("export", self.client.get(detail, {"export": "1"})),
                ("bulk", self.client.post(listing, {"action": "export_as_csv", "_selected_action": [log.pk]})),
            ):
                with self.subTest(role=role, surface=surface):
                    self.assertEqual(response.status_code, status)
                    if role != "reader":
                        self.assertNotContains(response, "fixture-view-control", status_code=status)
                    elif surface in ("bulk", "export"):
                        self.assertEqual(response["Content-Type"], "text/csv")
                        self.assertContains(response, "fixture-view-control")
