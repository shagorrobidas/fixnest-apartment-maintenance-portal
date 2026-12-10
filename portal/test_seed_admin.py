from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import User


@override_settings(DEBUG=True)
class UniversityDemoAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("admin", "admin@example.test")
        cls.staff = User.objects.create_user(
            "staff", "staff@example.test", is_staff=True
        )

    def test_superuser_can_run_seed_with_csrf_protection(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        url = reverse("admin_seed_university_demo")
        index = client.get(reverse("admin:index"))
        self.assertContains(index, "Seed university demo data")
        self.assertEqual(client.get(url).status_code, 405)

        with patch("portal.admin.call_command") as command:
            self.assertEqual(client.post(url).status_code, 403)
            command.assert_not_called()
            response = client.post(
                url, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
            )
            command.assert_called_once()
            self.assertEqual(command.call_args.args, ("seed_university_demo",))

        self.assertContains(response, "University demo data is ready.")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_staff_and_production_cannot_run_seed(self):
        url = reverse("admin_seed_university_demo")
        with patch("portal.admin.call_command") as command:
            self.client.force_login(self.staff)
            self.assertNotContains(
                self.client.get(reverse("admin:index")), "Seed university demo data"
            )
            self.assertEqual(self.client.post(url).status_code, 403)

            self.client.force_login(self.admin)
            with self.settings(DEBUG=False):
                self.assertNotContains(
                    self.client.get(reverse("admin:index")), "Seed university demo data"
                )
                self.assertEqual(self.client.post(url).status_code, 404)

            command.assert_not_called()
