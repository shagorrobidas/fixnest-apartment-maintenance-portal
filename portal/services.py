from django.db import transaction
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from .models import *

S = Ticket.Status
R = User.Role
ACTIVE = [S.SUBMITTED, S.ASSIGNED, S.WORK, S.REOPENED]


def visible(user, qs=None):
    if qs is None:
        qs = Ticket.objects.all()
    if not user.is_authenticated:
        return qs.none()
    if user.role == R.MANAGER:
        return qs.filter(unit__building__staff=user)
    if user.role == R.TECH:
        return qs.filter(assignee=user, unit__building__staff=user)
    return qs.filter(reporter=user)


def current_occupancies():
    today = timezone.localdate()
    return Occupancy.objects.filter(starts__lte=today).filter(
        Q(ends__isnull=True) | Q(ends__gt=today)
    )


LABELS = {
    "assign": "Assign technician",
    "triage": "Set priority & due date",
    "start": "Start work",
    "resolve": "Mark resolved",
    "close": "Confirm fixed",
    "reopen": "Still not fixed",
    "cancel": "Cancel ticket",
    "comment": "Add update",
    "internal": "Internal note",
    "ask": "Request more information",
    "reply": "Send requested information",
}


def available(u, t):
    s = t.status
    if s in (S.CLOSED, S.CANCELLED):
        return []
    out = ["comment"]
    if u.role == R.MANAGER:
        out += ["internal"]
        if s in ACTIVE:
            out += ["assign", "triage", "ask", "cancel"]
    elif u.role == R.TECH:
        if s == S.ASSIGNED:
            out += ["start"]
        if s == S.WORK:
            out += ["resolve"]
    elif u.role == R.RESIDENT:
        if s == S.RESOLVED:
            out += ["close", "reopen"]
        if s == S.SUBMITTED and not t.assignee_id:
            out += ["cancel"]
        if t.needs_info:
            out += ["reply"]
    if t.incident_id:
        out = [
            key for key in out if key not in ("assign", "start", "resolve", "cancel")
        ]
    return out


@transaction.atomic
def transition(user, pk, key, data):
    # Never lock a nullable join; lock the ticket itself and recheck scope.
    t = Ticket.objects.select_for_update().get(pk=pk)
    if not visible(user).filter(pk=pk).exists() or key not in available(user, t):
        raise PermissionDenied
    previous = t.status
    note = data.get("note") or ""
    target = None
    if key == "assign":
        candidate = data.get("assignee")
        if candidate:
            candidate = User.objects.select_for_update().filter(pk=candidate.pk).first()
        if (
            not candidate
            or candidate.role != R.TECH
            or not candidate.is_active
            or not candidate.buildings.filter(pk=t.unit.building_id).exists()
        ):
            raise ValidationError("Choose an active technician for this building.")
        t.assignee = candidate
        t.status = S.ASSIGNED
        note = f"Assigned to {candidate}. " + note
        target = candidate
    if key in ("assign", "triage"):
        t.priority = data["priority"]
        t.due_at = data.get("due_at")
    if key == "start":
        t.status = S.WORK
    if key == "resolve":
        t.status = S.RESOLVED
        t.resolved_at = timezone.now()
        t.needs_info = False
        target = t.reporter
    if key == "close":
        t.status = S.CLOSED
    if key == "reopen":
        t.incident = None
        t.status = S.REOPENED
        t.resolved_at = None
        t.assignee = None
        for m in t.unit.building.staff.filter(role=R.MANAGER, is_active=True):
            Notification.objects.create(
                recipient=m, ticket=t, text="Resident reopened a ticket"
            )
    if key == "cancel":
        t.status = S.CANCELLED
        t.needs_info = False
    if key == "ask":
        t.needs_info = True
        target = t.reporter
    if key == "reply":
        t.needs_info = False
        for m in t.unit.building.staff.filter(role=R.MANAGER, is_active=True):
            Notification.objects.create(
                recipient=m, ticket=t, text="Resident supplied more information"
            )
    t.save()
    Event.objects.create(
        ticket=t,
        actor=user,
        label=LABELS[key],
        note=note,
        internal=key == "internal",
        from_status=previous if previous != t.status else "",
        to_status=t.status if previous != t.status else "",
    )
    if target and target != user:
        Notification.objects.create(recipient=target, ticket=t, text=LABELS[key])
    photo = data.get("photo")
    if key == "resolve" and photo:
        Attachment.objects.create(ticket=t, uploader=user, image=photo, label="After")
    return t


@transaction.atomic
def change_occupancy(manager, resident, unit=None):
    person = User.objects.select_for_update().get(pk=resident.pk)
    if (
        person.role != R.RESIDENT
        or not manager.buildings.filter(pk__in=person.buildings.values("pk")).exists()
    ):
        raise PermissionDenied
    old = current_occupancies().filter(resident=person).first()
    if old and not manager.buildings.filter(pk=old.unit.building_id).exists():
        raise PermissionDenied
    if unit:
        unit = Unit.objects.select_for_update().get(pk=unit.pk)
        if (
            not unit.active
            or not manager.buildings.filter(pk=unit.building_id).exists()
        ):
            raise PermissionDenied
        if old and old.unit_id == unit.pk:
            raise ValidationError("Resident already occupies this unit.")
    if old:
        old.ends = timezone.localdate()
        old.save(update_fields=["ends"])
    if unit:
        RentalListing.objects.filter(unit=unit, published=True).update(
            published=False, version=F("version") + 1
        )
        return Occupancy.objects.create(
            unit=unit, resident=person, starts=timezone.localdate()
        )
    if not old:
        raise ValidationError("No active occupancy to end.")
