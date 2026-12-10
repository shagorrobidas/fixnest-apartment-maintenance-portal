import secrets
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from portal.models import *


class Command(BaseCommand):
    help = "Create fictional demo users, buildings, occupancy and sample tickets. Local mode only."

    @transaction.atomic
    def handle(self, *args, **opts):
        if not settings.DEBUG:
            raise CommandError("Demo seeding is prohibited in production mode.")
        if User.objects.filter(username__startswith="demo-").exists():
            raise CommandError("Demo users already exist; use a fresh database.")
        b = Building.objects.create(name="Cedar Court")
        c = Building.objects.create(name="Maple Heights")
        plumbing = Category.objects.create(name="Plumbing")
        electrical = Category.objects.create(name="Electrical")
        Category.objects.create(name="General maintenance")
        for building, number, floor in [
            (b, "A-101", 1),
            (b, "B-302", 3),
            (b, "B-303", 3),
            (c, "C-201", 2),
        ]:
            Unit.objects.create(building=building, number=number, floor=floor)
        credentials = []
        accounts = [
            ("manager", "Nadia Ahmed", User.Role.MANAGER, b, None),
            ("resident", "Ari Hasan", User.Role.RESIDENT, b, "B-302"),
            ("tech", "Rafi Karim", User.Role.TECH, b, None),
            ("resident-2", "Mira Rahman", User.Role.RESIDENT, b, "A-101"),
            ("resident-3", "Sami Islam", User.Role.RESIDENT, c, "C-201"),
        ]
        for key, name, role, building, unit_number in accounts:
            username = f"demo-{key}"
            password = secrets.token_urlsafe(15)
            user = User.objects.create_user(
                username=username,
                email=f"{username}@example.test",
                password=password,
                first_name=name,
                role=role,
                specialty="Plumbing" if key == "tech" else "",
            )
            user.buildings.add(building)
            if key == "manager":
                user.buildings.add(c)
            if unit_number:
                assigned_unit = Unit.objects.get(building=building, number=unit_number)
                Occupancy.objects.create(
                    unit=assigned_unit, resident=user, starts=timezone.localdate()
                )
                if key == "resident":
                    resident, unit = user, assigned_unit
            if key == "tech":
                tech = user
            credentials.append((username, password))
        t = Ticket.objects.create(
            reporter=resident,
            unit=unit,
            category=plumbing,
            title="Kitchen sink leaking",
            description="Water collects below the sink when the tap is running.",
            priority=Ticket.Priority.HIGH,
        )
        Event.objects.create(ticket=t, actor=resident, label="Request submitted")
        t = Ticket.objects.create(
            reporter=resident,
            unit=unit,
            category=electrical,
            title="Hall light flickers",
            description="Light flickers for a few seconds after switching on.",
            status=Ticket.Status.ASSIGNED,
            assignee=tech,
        )
        Event.objects.create(ticket=t, actor=resident, label="Request submitted")
        self.stdout.write(self.style.SUCCESS("Local-only fictional demo accounts:"))
        for user, pw in credentials:
            self.stdout.write(f"{user}: {pw}")
