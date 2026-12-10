from django.test import TestCase
from django.urls import reverse

from .models import (
    Building,
    Category,
    MaintenanceIncident,
    Notification,
    Ticket,
    Unit,
    User,
)


class IncidentWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.building = Building.objects.create(name="Meghna")
        other = Building.objects.create(name="Padma")
        cls.unit = Unit.objects.create(
            building=cls.building, number="A1", block="A", floor=1
        )
        cls.other_unit = Unit.objects.create(building=other, number="A1", floor=1)
        cls.category = Category.objects.create(name="Water")
        for name, role, building in [
            ("manager", "manager", cls.building),
            ("resident", "resident", cls.building),
            ("neighbor", "resident", cls.building),
            ("tech", "technician", cls.building),
            ("backup", "technician", cls.building),
            ("outsider", "manager", other),
        ]:
            person = User.objects.create_user(
                name, email=f"{name}@example.test", role=role
            )
            person.buildings.add(building)
            setattr(cls, name, person)

    def setUp(self):
        self.client.force_login(self.manager)
        self.first = self.ticket(self.resident, "Water stopped")
        self.second = self.ticket(self.neighbor, "No water upstairs")
        self.url = reverse("incident_create", args=[self.first.pk])

    def ticket(self, reporter, title, unit=None):
        return Ticket.objects.create(
            reporter=reporter,
            title=title,
            unit=unit or self.unit,
            category=self.category,
            description="Private report details",
        )

    def create(self):
        self.assertContains(
            self.client.get(reverse("detail", args=[self.first.pk])), self.url
        )
        response = self.client.post(
            self.url,
            {
                "tickets": [self.second.pk],
                "assignee": self.tech.pk,
                "title": "Water pump failure",
            },
        )
        self.job = MaintenanceIncident.objects.get()
        self.detail = reverse("incident_detail", args=[self.job.pk])
        self.assertRedirects(response, self.detail)

    def submit(self, **data):
        self.job.refresh_from_db()
        return self.client.post(self.detail, {"revision": self.job.revision, **data})

    def test_assignment_progress_notifications_and_independent_resolution(self):
        self.create()
        self.assertEqual(
            self.job.tickets.filter(assignee=self.tech, status="assigned").count(), 2
        )
        self.assertEqual(Notification.objects.filter(recipient=self.tech).count(), 1)
        workload = self.client.get(reverse("dashboard")).context["workload"]
        self.assertEqual(
            next(person.jobs for person in workload if person.pk == self.tech.pk), 1
        )
        self.client.force_login(self.tech)
        self.assertContains(self.client.get(reverse("dashboard")), self.job.title)
        self.assertEqual(
            self.client.post(
                reverse("action", args=[self.first.pk, "start"])
            ).status_code,
            403,
        )
        self.assertRedirects(
            self.submit(intent="progress", action="start"), self.detail
        )
        self.assertRedirects(
            self.submit(
                intent="progress", action="update", note="Pump replacement underway"
            ),
            self.detail,
        )
        self.assertEqual(self.job.tickets.filter(status="in_progress").count(), 2)
        self.assertRedirects(
            self.submit(intent="progress", action="resolve", note="Supply restored"),
            self.detail,
        )
        self.assertEqual(
            self.job.tickets.filter(
                status="resolved", resolved_at__isnull=False
            ).count(),
            2,
        )
        self.client.force_login(self.resident)
        own = self.client.get(reverse("detail", args=[self.first.pk]))
        self.assertContains(own, "Pump replacement underway")
        self.assertContains(own, "Supply restored")
        self.assertNotContains(own, self.second.title)
        self.assertEqual(self.client.get(self.detail).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("detail", args=[self.second.pk])).status_code, 404
        )
        self.client.post(
            reverse("action", args=[self.first.pk, "reopen"]),
            {"note": "Still low pressure"},
        )
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, "reopened")
        self.assertIsNone(self.first.incident_id)
        self.client.force_login(self.neighbor)
        self.client.post(reverse("action", args=[self.second.pk, "close"]))
        self.second.refresh_from_db()
        self.assertEqual(self.second.status, "closed")

    def test_scoped_linking_reassignment_and_retries(self):
        unrelated = self.ticket(self.neighbor, "Other building", self.other_unit)
        response = self.client.post(
            self.url,
            {"tickets": [unrelated.pk], "assignee": self.tech.pk, "title": "Pump"},
        )
        self.assertIn("tickets", response.context["form"].errors)
        self.assertFalse(MaintenanceIncident.objects.exists())
        self.create()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        extra = self.ticket(self.resident, "Pump noise")
        self.assertRedirects(
            self.submit(intent="link", tickets=[extra.pk]), self.detail
        )
        self.assertRedirects(
            self.submit(intent="reassign", assignee=self.backup.pk), self.detail
        )
        self.assertEqual(self.job.tickets.filter(assignee=self.backup).count(), 3)
        self.client.force_login(self.tech)
        self.assertEqual(self.client.get(self.detail).status_code, 404)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.detail).status_code, 404)
        self.client.force_login(self.backup)
        self.assertEqual(
            self.submit(intent="link", tickets=[unrelated.pk]).status_code, 403
        )
        self.submit(intent="progress", action="update", note="Checking valve")
        self.client.post(
            self.detail,
            {
                "intent": "progress",
                "action": "update",
                "note": "Checking valve",
                "revision": self.job.revision,
            },
        )
        self.assertEqual(self.job.updates.filter(note="Checking valve").count(), 1)
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.resident, text="মেরামতের অগ্রগতি"
            ).count(),
            1,
        )
