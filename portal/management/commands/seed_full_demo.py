import secrets
from datetime import timedelta
from io import BytesIO, StringIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from portal.models import (
    Attachment,
    Category,
    Event,
    Notification,
    Occupancy,
    Ticket,
    User,
)
from portal.services import transition


def panel_diagram(repaired):
    image = Image.new("RGB", (320, 200), "#e7e9eb")
    draw = ImageDraw.Draw(image)
    draw.rectangle((70, 28, 250, 173), fill="#d0b398", outline="#573f32", width=4)
    if not repaired:
        draw.line(
            [(142, 30), (151, 60), (139, 83), (151, 110)], fill="#573f32", width=3
        )
    draw.text(
        (12, 8),
        "Cabinet panel - " + ("after repair" if repaired else "before repair"),
        fill="black",
    )
    data = BytesIO()
    image.save(data, "JPEG")
    return ContentFile(data.getvalue(), name="panel.jpg")


class Command(BaseCommand):
    help = (
        "Populate a local demo with an administrator and maintenance workflow examples."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Demo seeding is prohibited in production mode.")

        output = StringIO()
        files = []
        try:
            with transaction.atomic():
                if not User.objects.filter(username="demo-manager").exists():
                    call_command("seed_demo", stdout=output)
                admin, password = self.ensure_admin()
                if password:
                    output.write(f"New local administrator: demo-admin / {password}\n")
                manager = User.objects.select_for_update().get(username="demo-manager")
                admin.buildings.add(*manager.buildings.all())
                self.seed_tickets(manager, files)
        except Exception:
            for field in files:
                field.storage.delete(field.name)
            raise

        self.stdout.write(output.getvalue() + "Full local demo is ready.")

    def ensure_admin(self):
        username = "demo-admin"
        email = "demo-admin@example.test"
        admin = User.objects.filter(username=username).first()
        if admin:
            if not (
                admin.email == email
                and admin.is_superuser
                and admin.is_staff
                and admin.is_active
            ):
                raise CommandError("The demo administrator username is already in use.")
            return admin, None
        password = secrets.token_urlsafe(18)
        admin = User.objects.create_superuser(
            username,
            email,
            password,
            first_name="Demo",
            last_name="Administrator",
            role=User.Role.MANAGER,
        )
        return admin, password

    def seed_tickets(self, manager, files):
        tech = User.objects.get(username="demo-tech")
        # Each sequence starts at submission and follows the same transitions as the portal.
        scenarios = [
            (
                "demo-resident-3",
                "Window latch sticks",
                "The latch catches when opening the bedroom window.",
                "General maintenance",
                "normal",
                [("ask", "Which side of the window sticks?")],
            ),
            (
                "demo-resident-2",
                "Bathroom supply line dripping",
                "Water is pooling below the bathroom basin.",
                "Plumbing",
                "urgent",
                [
                    ("assign", ""),
                    ("internal", "Replacement hose is in the storeroom."),
                    ("start", ""),
                ],
            ),
            (
                "demo-resident",
                "Cracked cabinet panel",
                "The panel below the sink has split.",
                "General maintenance",
                "normal",
                [("assign", ""), ("start", ""), ("resolve", "Replaced the panel.")],
            ),
            (
                "demo-resident-2",
                "Loose tap handle",
                "The kitchen tap handle turns without opening the valve.",
                "Plumbing",
                "high",
                [
                    ("assign", ""),
                    ("start", ""),
                    ("resolve", "Replaced the handle."),
                    ("close", "The tap works again."),
                ],
            ),
            (
                "demo-resident",
                "Outlet loses power",
                "The desk outlet cuts out intermittently.",
                "Electrical",
                "high",
                [
                    ("assign", ""),
                    ("start", ""),
                    ("resolve", "Replaced the outlet."),
                    ("reopen", "Power still cuts out."),
                ],
            ),
            (
                "demo-resident-3",
                "Door closer squeaks",
                "The entry door squeaks when closing.",
                "General maintenance",
                "normal",
                [("cancel", "Duplicate request.")],
            ),
        ]
        for username, title, description, category, priority, actions in scenarios:
            resident = User.objects.get(username=username)
            if Ticket.objects.filter(reporter=resident, title=title).exists():
                continue
            occupancy = Occupancy.objects.get(resident=resident, ends=None)
            ticket = Ticket.objects.create(
                reporter=resident,
                unit=occupancy.unit,
                title=title,
                description=description,
                priority=priority,
                category=Category.objects.get(name=category),
            )
            Event.objects.create(
                ticket=ticket, actor=resident, label="Request submitted"
            )
            Notification.objects.create(
                ticket=ticket, recipient=manager, text="New maintenance request"
            )
            for action, note in actions:
                actor = manager
                data = {"note": note}
                if action == "assign":
                    data.update(
                        assignee=tech,
                        priority=priority,
                        due_at=timezone.now() + timedelta(days=1),
                    )
                elif action in ("start", "resolve"):
                    actor = tech
                elif action in ("cancel", "reopen", "close"):
                    actor = resident
                transition(actor, ticket.pk, action, data)
            if title == "Cracked cabinet panel":
                for label, uploader in [("Before", resident), ("After", tech)]:
                    photo = Attachment(ticket=ticket, uploader=uploader, label=label)
                    photo.image.save(
                        "panel.jpg", panel_diagram(label == "After"), save=False
                    )
                    files.append(photo.image)
                    photo.save()
