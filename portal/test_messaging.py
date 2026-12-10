from django.test import TestCase
from django.urls import reverse

from .models import Building, Category, DirectMessage, Ticket, Unit, User


class MessagingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.building = Building.objects.create(name="Elm Court")
        cls.other = Building.objects.create(name="Birch Court")

        def account(name, role, building):
            person = User.objects.create_user(
                name, email=name + "@example.test", role=role, password="example123"
            )
            person.buildings.add(building)
            return person

        cls.manager = account("manager", User.Role.MANAGER, cls.building)
        cls.resident = account("resident", User.Role.RESIDENT, cls.building)
        cls.neighbor = account("neighbor", User.Role.RESIDENT, cls.building)
        cls.tech = account("tech", User.Role.TECH, cls.building)
        cls.outsider = account("other-manager", User.Role.MANAGER, cls.other)

    def send(self, person, text):
        return self.client.post(
            reverse("compose_message"), {"recipient": person.pk, "body": text}
        )

    def test_conversation_reply_and_unread(self):
        self.client.force_login(self.resident)
        self.assertRedirects(
            self.send(self.manager, "When is the inspection?"),
            reverse("conversation", args=[self.manager.pk]),
        )
        self.client.force_login(self.manager)
        inbox = self.client.get(reverse("inbox"))
        self.assertContains(inbox, "1 unread")
        self.assertContains(inbox, "When is the inspection?")
        thread = reverse("conversation", args=[self.resident.pk])
        self.assertContains(self.client.get(thread), "When is the inspection?")
        self.assertTrue(DirectMessage.objects.get().read)
        self.assertRedirects(
            self.client.post(thread, {"body": "Tomorrow morning."}), thread
        )
        self.client.force_login(self.resident)
        inbox = self.client.get(reverse("inbox"))
        self.assertContains(inbox, "Tomorrow morning.")
        self.assertEqual(inbox.context["page_obj"].paginator.count, 1)
        self.assertContains(inbox, "1 unread")

    def test_private_history_and_revoked_contact(self):
        DirectMessage.objects.create(
            sender=self.resident, recipient=self.manager, body="Private request"
        )
        self.client.force_login(self.neighbor)
        self.assertNotContains(self.client.get(reverse("inbox")), "Private request")
        for person in (self.manager, self.resident):
            thread = reverse("conversation", args=[person.pk])
            self.assertEqual(self.client.get(thread).status_code, 404)
            self.assertEqual(
                self.client.post(thread, {"body": "Hello"}).status_code, 404
            )
        self.resident.buildings.remove(self.building)
        self.client.force_login(self.manager)
        url = reverse("conversation", args=[self.resident.pk])
        self.assertContains(self.client.get(url), "read-only")
        self.assertEqual(self.client.post(url, {"body": "Hello"}).status_code, 403)
        self.assertEqual(DirectMessage.objects.count(), 1)

    def test_compose_validates_current_contact_and_body(self):
        self.client.force_login(self.resident)
        self.assertContains(
            self.client.get(reverse("compose_message")), "Choose a person"
        )
        for person in (self.resident, self.neighbor, self.outsider, self.tech):
            self.assertFormError(
                self.send(person, "Hello").context["form"],
                "recipient",
                "Select a valid choice. That choice is not one of the available choices.",
            )
        for body in ("  ", "x" * 3001):
            response = self.send(self.manager, body)
            self.assertIn("body", response.context["form"].errors)
        self.manager.is_active = False
        self.manager.save(update_fields=["is_active"])
        self.send(self.manager, "Hello")
        self.assertFalse(DirectMessage.objects.exists())

    def test_assigned_technician_contact_in_both_directions(self):
        ticket = Ticket.objects.create(
            reporter=self.resident,
            assignee=self.tech,
            title="Leak",
            unit=Unit.objects.create(building=self.building, number="1A"),
            category=Category.objects.create(name="Plumbing"),
        )
        self.client.force_login(self.tech)
        self.assertEqual(
            self.send(self.resident, "Is the sink accessible?").status_code, 302
        )
        self.client.force_login(self.resident)
        self.assertRedirects(
            self.send(self.tech, "Yes."), reverse("conversation", args=[self.tech.pk])
        )
        ticket.assignee = None
        ticket.save()
        response = self.send(self.tech, "Hello again")
        self.assertIn("recipient", response.context["form"].errors)

    def test_read_only_marks_displayed_incoming_messages(self):
        DirectMessage.objects.bulk_create(
            [
                DirectMessage(sender=self.manager, recipient=self.resident, body=str(i))
                for i in range(31)
            ]
        )
        self.client.force_login(self.resident)
        thread = reverse("conversation", args=[self.manager.pk])
        self.assertContains(self.client.get(thread), "Older messages")
        self.assertEqual(self.resident.received_messages.filter(read=False).count(), 1)
        self.assertContains(self.client.get(thread, {"page": 2}), "Newer messages")
        self.assertFalse(self.resident.received_messages.filter(read=False).exists())

    def test_login_required(self):
        for url in (
            reverse("inbox"),
            reverse("compose_message"),
            reverse("conversation", args=[self.manager.pk]),
        ):
            self.assertRedirects(self.client.get(url), "/login/?next=" + url)
