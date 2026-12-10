from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Value, When
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .models import (
    Event,
    IncidentUpdate,
    MaintenanceIncident,
    Notification,
    Ticket,
    User,
)
from .services import ACTIVE, visible
from .views import roles

Status = MaintenanceIncident.Status


def incident_scope(user):
    incidents = MaintenanceIncident.objects.filter(building__staff=user)
    if user.role == User.Role.TECH:
        incidents = incidents.filter(assignee=user)
    return incidents


def candidates(building_id):
    return Ticket.objects.filter(
        unit__building_id=building_id, incident__isnull=True, status__in=ACTIVE
    )


class TicketChoice(forms.ModelMultipleChoiceField):
    def label_from_instance(self, ticket):
        return f"{ticket.reference} · {ticket.unit.number} · {ticket.category} · {ticket.title}"


class LinkForm(forms.Form):
    tickets = TicketChoice(
        queryset=Ticket.objects.none(),
        label="সম্পর্কিত রিপোর্ট",
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, building_id, source=None, **kwargs):
        super().__init__(*args, **kwargs)
        options = candidates(building_id).select_related("unit", "category")
        if source:
            options = (
                options.exclude(pk=source.pk)
                .annotate(
                    rank=Case(
                        When(
                            category_id=source.category_id,
                            unit__block=source.unit.block,
                            then=Value(0),
                        ),
                        When(category_id=source.category_id, then=Value(1)),
                        default=Value(2),
                        output_field=IntegerField(),
                    )
                )
                .order_by("rank", "-created_at", "pk")
            )
        self.fields["tickets"].queryset = options


class CreateForm(LinkForm):
    title = forms.CharField(max_length=120, label="সমস্যার শিরোনাম")
    assignee = forms.ModelChoiceField(
        queryset=User.objects.none(), label="দায়িত্বপ্রাপ্ত টেকনিশিয়ান"
    )
    field_order = ["title", "assignee", "tickets"]

    def __init__(self, *args, building_id, **kwargs):
        super().__init__(*args, building_id=building_id, **kwargs)
        self.fields["assignee"].queryset = technicians(building_id)


def technicians(building_id):
    return User.objects.filter(
        role=User.Role.TECH, buildings=building_id, is_active=True
    )


def locked_selection(building_id, ids):
    tickets = list(
        candidates(building_id).select_for_update().filter(pk__in=ids).order_by("pk")
    )
    if len(tickets) != len(ids):
        raise ValidationError("রিপোর্টের অবস্থা বদলেছে। তালিকা দেখে আবার নির্বাচন করুন।")
    return tickets


def record_update(
    incident, tickets, actor, label, note="", *, link=False, notify_tech=False
):
    now = timezone.now()
    IncidentUpdate.objects.create(
        incident=incident, actor=actor, label=label, note=note
    )
    events = []
    alerts = {}
    for ticket in tickets:
        previous = ticket.status
        if link:
            ticket.incident = incident
        ticket.status = incident.status
        ticket.assignee_id = incident.assignee_id
        ticket.updated_at = now
        if incident.status == Status.RESOLVED:
            ticket.resolved_at = now
            ticket.needs_info = False
        events.append(
            Event(
                ticket=ticket,
                actor=actor,
                label=label,
                note=note,
                from_status=previous if previous != ticket.status else "",
                to_status=ticket.status if previous != ticket.status else "",
            )
        )
        alerts.setdefault(
            ticket.reporter_id,
            Notification(ticket=ticket, recipient_id=ticket.reporter_id, text=label),
        )
    Ticket.objects.bulk_update(
        tickets,
        ["incident", "status", "assignee", "updated_at", "resolved_at", "needs_info"],
    )
    Event.objects.bulk_create(events)
    if notify_tech and tickets:
        alerts[incident.assignee_id] = Notification(
            ticket=tickets[0], recipient_id=incident.assignee_id, text=label
        )
    Notification.objects.bulk_create(alerts.values())


@roles(User.Role.MANAGER, User.Role.TECH)
def board(request):
    rows = (
        incident_scope(request.user)
        .select_related("building", "assignee")
        .annotate(total=Count("tickets"))
    )
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    return render(request, "incidents/board.html", {"page_obj": page})


@roles(User.Role.MANAGER)
def create(request, pk):
    source = get_object_or_404(
        visible(request.user).select_related("unit"),
        pk=pk,
        incident__isnull=True,
        status__in=ACTIVE,
    )
    building_id = source.unit.building_id
    form = CreateForm(
        request.POST if request.method == "POST" else None,
        building_id=building_id,
        source=source,
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                ids = {source.pk, *(t.pk for t in form.cleaned_data["tickets"])}
                tickets = locked_selection(building_id, ids)
                tech = (
                    technicians(building_id)
                    .select_for_update()
                    .filter(pk=form.cleaned_data["assignee"].pk)
                    .first()
                )
                if not tech:
                    raise ValidationError("এই ভবনের একজন সক্রিয় টেকনিশিয়ান বেছে নিন।")
                status = (
                    Status.WORK
                    if any(t.status == Status.WORK for t in tickets)
                    else Status.ASSIGNED
                )
                incident = MaintenanceIncident.objects.create(
                    building_id=building_id,
                    title=form.cleaned_data["title"],
                    assignee=tech,
                    status=status,
                )
                record_update(
                    incident,
                    tickets,
                    request.user,
                    "একই সমস্যার রিপোর্ট যুক্ত হয়েছে",
                    link=True,
                    notify_tech=True,
                )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            return redirect("incident_detail", pk=incident.pk)
    return render(request, "incidents/create.html", {"source": source, "form": form})


class ProgressForm(forms.Form):
    action = forms.ChoiceField(label="পরিবর্তন")
    note = forms.CharField(
        label="বাসিন্দাদের জন্য আপডেট",
        max_length=1500,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, incident, user, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("update", "অগ্রগতি জানান")]
        if user.role == User.Role.TECH:
            choices += (
                [("start", "কাজ শুরু করুন")]
                if incident.status == Status.ASSIGNED
                else [("resolve", "সমাধান জানান")]
            )
        self.fields["action"].choices = choices

    def clean(self):
        data = super().clean()
        if data.get("action") in ("update", "resolve") and not data.get("note"):
            self.add_error("note", "বাসিন্দাদের জন্য সংক্ষিপ্ত বিবরণ লিখুন।")
        return data


@roles(User.Role.MANAGER, User.Role.TECH)
@transaction.atomic
def detail(request, pk):
    posting = request.method == "POST"
    scope = incident_scope(request.user)
    incident = get_object_or_404(scope.select_for_update() if posting else scope, pk=pk)
    manager = request.user.role == User.Role.MANAGER
    intent = request.POST.get("intent", "progress")
    progress = ProgressForm(
        request.POST if posting and intent == "progress" else None,
        incident=incident,
        user=request.user,
    )
    link_form = (
        LinkForm(
            request.POST if posting and intent == "link" else None,
            building_id=incident.building_id,
        )
        if manager
        else None
    )
    reassign = forms.Form(request.POST if posting and intent == "reassign" else None)
    if manager:
        reassign.fields["assignee"] = forms.ModelChoiceField(
            queryset=technicians(incident.building_id).exclude(pk=incident.assignee_id),
            label="নতুন টেকনিশিয়ান",
        )
    if posting:
        if incident.status == Status.RESOLVED or request.POST.get("revision") != str(
            incident.revision
        ):
            messages.warning(request, "কাজের অবস্থা বদলেছে। সর্বশেষ তথ্য দেখে আবার চেষ্টা করুন।")
            return redirect("incident_detail", pk=pk)
        forms_by_intent = {"progress": progress}
        if manager:
            forms_by_intent.update(link=link_form, reassign=reassign)
        if intent not in forms_by_intent:
            raise PermissionDenied
        form = forms_by_intent[intent]
        if form.is_valid():
            note = ""
            if intent == "link":
                try:
                    tickets = locked_selection(
                        incident.building_id,
                        {t.pk for t in form.cleaned_data["tickets"]},
                    )
                except ValidationError as exc:
                    form.add_error("tickets", exc)
                label = "একই সমস্যার রিপোর্ট যুক্ত হয়েছে"
            else:
                tickets = list(incident.tickets.select_for_update().order_by("pk"))
                if intent == "reassign":
                    tech = (
                        technicians(incident.building_id)
                        .select_for_update()
                        .filter(pk=form.cleaned_data["assignee"].pk)
                        .first()
                    )
                    if tech:
                        incident.assignee = tech
                    else:
                        form.add_error("assignee", "এই টেকনিশিয়ান এখন উপলব্ধ নেই।")
                    label = "টেকনিশিয়ানের দায়িত্ব হালনাগাদ হয়েছে"
                else:
                    action = form.cleaned_data["action"]
                    note = form.cleaned_data["note"]
                    label = {
                        "start": "মেরামতের কাজ শুরু হয়েছে",
                        "update": "মেরামতের অগ্রগতি",
                        "resolve": "মেরামতের কাজ সম্পন্ন হয়েছে",
                    }[action]
                    if action == "start":
                        incident.status = Status.WORK
                    elif action == "resolve":
                        incident.status = Status.RESOLVED
            if not form.errors:
                incident.revision += 1
                incident.save()
                record_update(
                    incident,
                    tickets,
                    request.user,
                    label,
                    note,
                    link=intent == "link",
                    notify_tech=intent == "reassign",
                )
                return redirect("incident_detail", pk=pk)
    tickets = incident.tickets.select_related("unit", "category").order_by("pk")
    return render(
        request,
        "incidents/detail.html",
        {
            "incident": incident,
            "tickets": tickets,
            "progress": progress,
            "link_form": link_form,
            "reassign": reassign,
            "manager": manager,
            "updates": incident.updates.select_related("actor"),
        },
    )
