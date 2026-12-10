from django.db.models import Exists, OuterRef
import logging
import secrets
import uuid
from contextlib import ExitStack
from functools import partial, wraps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.contrib.auth.views import PasswordResetConfirmView
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, DurationField, ExpressionWrapper
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_http_methods
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from .forms import *
from .site_text import load_text
from .services import *

log = logging.getLogger(__name__)


def roles(*allowed):
    def outer(fn):
        @login_required
        @wraps(fn)
        def wrapper(request, *args, **kwargs):
            if request.user.role not in allowed:
                raise PermissionDenied
            return fn(request, *args, **kwargs)

        return wrapper

    return outer


def shell(request):
    if not request.user.is_authenticated:
        return {}
    return {
        "show_university_demo_seed": settings.DEBUG and request.user.is_superuser,
        "notice_count": request.user.notices.filter(read=False).count(),
        "unread_message_count": request.user.received_messages.filter(
            read=False
        ).count(),
        "pending_document_count": request.user.document_requests.filter(
            submitted_at__isnull=True
        ).count(),
    }


def query(u):
    return visible(u).select_related(
        "reporter", "unit__building", "category", "assignee", "incident"
    )


@login_required
def dashboard(request):
    u = request.user
    qs = query(u)
    now = timezone.now()
    counts = qs.aggregate(
        open=Count("id", filter=Q(status__in=ACTIVE)),
        due=Count("id", filter=Q(status__in=ACTIVE, due_at__lt=now)),
        awaiting=Count("id", filter=Q(status=S.RESOLVED)),
        closed=Count("id", filter=Q(status=S.CLOSED)),
    )
    cards = [
        ("Active tickets", counts["open"], "active"),
        ("Overdue", counts["due"], "overdue"),
        ("Awaiting confirmation", counts["awaiting"], "resolved"),
        ("Closed", counts["closed"], "closed"),
    ]
    occupancy_cards = []
    if u.role == R.MANAGER:
        units = Unit.objects.filter(active=True, building__staff=u)
        occupied = (
            units.filter(occupancies__in=current_occupancies()).distinct().count()
        )
        total = units.count()
        occupancy_cards = [
            ("Total units", total, ""),
            ("Occupied", occupied, "occupied"),
            ("Vacant", total - occupied, "vacant"),
        ]
        attention = qs.filter(
            Q(status__in=ACTIVE, priority=Ticket.Priority.URGENT)
            | Q(status__in=ACTIVE, due_at__lt=now)
            | Q(status__in=[S.REOPENED, S.SUBMITTED])
        )[:6]
    elif u.role == R.RESIDENT:
        attention = qs.filter(
            Q(status=S.RESOLVED) | Q(needs_info=True, status__in=ACTIVE)
        )[:6]
    else:
        attention = qs.filter(status__in=ACTIVE, incident__isnull=True).order_by(
            F("due_at").asc(nulls_last=True), "created_at"
        )[:6]
    return render(
        request,
        "dashboard.html",
        {
            "cards": cards,
            "occupancy_cards": occupancy_cards,
            "attention": attention,
            "rows": qs[:8],
            "shared_jobs": u.maintenance_incidents.filter(building__staff=u)
            .exclude(status=MaintenanceIncident.Status.RESOLVED)
            .select_related("building")
            if u.role == R.TECH
            else [],
            "announcements": u.dashboard_announcements.active_at(now)
            .select_related("author")
            .annotate(
                confirmed=Exists(
                    Announcement.acknowledged_by.through.objects.filter(
                        announcement_id=OuterRef("pk"), user_id=u.pk
                    )
                )
            ),
            "workload": User.objects.filter(
                role=R.TECH, buildings__in=u.buildings.all(), is_active=True
            )
            .annotate(
                jobs=Count(
                    "assigned",
                    filter=Q(
                        assigned__status__in=ACTIVE,
                        assigned__unit__building__staff=u,
                        assigned__incident__isnull=True,
                    ),
                    distinct=True,
                )
                + Count(
                    "maintenance_incidents",
                    filter=Q(
                        maintenance_incidents__building__staff=u,
                        maintenance_incidents__status__in=["assigned", "in_progress"],
                    ),
                    distinct=True,
                )
            )
            .distinct()[:8]
            if u.role == R.MANAGER
            else [],
        },
    )


@login_required
def tickets(request):
    qs = query(request.user)
    f = request.GET
    term = f.get("q", "").strip()[:120]
    if term:
        code = term.removeprefix("FN-").removeprefix("fn-")
        qs = qs.filter(
            Q(title__icontains=term)
            | Q(
                pk=int(code)
                if code.isascii() and code.isdigit() and len(code) < 18
                else 0
            )
        )
    status = f.get("status")
    if status == "active":
        qs = qs.filter(status__in=ACTIVE)
    elif status == "overdue":
        qs = qs.filter(status__in=ACTIVE, due_at__lt=timezone.now())
    elif status in S.values:
        qs = qs.filter(status=status)
    if f.get("priority") in Ticket.Priority.values:
        qs = qs.filter(priority=f["priority"])
    for param, field in [
        ("category", "category_id"),
        ("building", "unit__building_id"),
        ("tech", "assignee_id"),
    ]:
        val = f.get(param, "")
        if val.isascii() and val.isdigit() and len(val) < 18:
            qs = qs.filter(**{field: int(val)})
    if request.user.role == R.TECH:
        qs = qs.order_by(F("due_at").asc(nulls_last=True), "-updated_at")
    page = Paginator(qs, 15).get_page(f.get("page"))
    return render(
        request,
        "tickets.html",
        {
            "page_obj": page,
            "rows": page,
            "statuses": [("active", "Active"), ("overdue", "Overdue"), *S.choices],
            "priorities": Ticket.Priority.choices,
            "categories": Category.objects.all(),
            "buildings": Building.objects.filter(
                unit__ticket__in=visible(request.user)
            ).distinct(),
            "techs": User.objects.filter(assigned__in=visible(request.user)).distinct()
            if request.user.role == R.MANAGER
            else [],
            "filters": f,
        },
    )


@roles(R.RESIDENT)
def new_ticket(request):
    occ = (
        current_occupancies()
        .select_related("unit__building")
        .filter(resident=request.user, unit__active=True)
        .first()
    )
    if not occ:
        messages.error(
            request,
            "Ask your manager to assign you an active unit before reporting a problem.",
        )
        return redirect("dashboard")
    form = TicketForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.pk)
            if not current_occupancies().filter(pk=occ.pk, unit__active=True).exists():
                form.add_error(None, "Your unit assignment changed. Reload the page.")
            else:
                ticket = form.save(commit=False)
                ticket.reporter = request.user
                ticket.unit = occ.unit
                ticket.save()
                Event.objects.create(
                    ticket=ticket, actor=request.user, label="Request submitted"
                )
                for m in ticket.unit.building.staff.filter(
                    role=R.MANAGER, is_active=True
                ):
                    Notification.objects.create(
                        recipient=m, ticket=ticket, text="New maintenance request"
                    )
                if form.cleaned_data["photo"]:
                    Attachment.objects.create(
                        ticket=ticket,
                        uploader=request.user,
                        image=form.cleaned_data["photo"],
                        label="Before",
                    )
                messages.success(
                    request,
                    ticket.reference
                    + " "
                    + load_text(request)[0]["workflow"]["ticket_submitted"],
                )
                return redirect("detail", pk=ticket.pk)
    return render(
        request,
        "form.html",
        {
            "heading": "Report a problem",
            "subtitle": str(occ.unit),
            "form": form,
            "emergency": True,
            "submit": "Submit request",
        },
    )


@login_required
def detail(request, pk):
    t = get_object_or_404(query(request.user), pk=pk)
    events = t.events.select_related("actor")
    if request.user.role != R.MANAGER:
        events = events.filter(internal=False)
    return render(
        request,
        "detail.html",
        {
            "ticket": t,
            "events": events,
            "photos": t.photos.all(),
            "actions": [(key, LABELS[key]) for key in available(request.user, t)],
            "can_group": request.user.role == R.MANAGER
            and not t.incident_id
            and t.status in ACTIVE,
            "can_edit": request.user.role == R.RESIDENT
            and t.status == S.SUBMITTED
            and not t.assignee_id,
        },
    )


@roles(R.RESIDENT)
def edit_ticket(request, pk):
    t = get_object_or_404(query(request.user), pk=pk)
    if t.status != S.SUBMITTED or t.assignee_id:
        raise PermissionDenied
    form = TicketForm(request.POST or None, request.FILES or None, instance=t)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            actual = Ticket.objects.select_for_update().get(pk=pk)
            if actual.status != S.SUBMITTED or actual.assignee_id:
                raise PermissionDenied
            for field in ("title", "description", "category"):
                setattr(actual, field, form.cleaned_data[field])
            actual.description_html = form.instance.description_html
            actual.save(
                update_fields=[
                    "title",
                    "description",
                    "description_html",
                    "category",
                    "updated_at",
                ]
            )
            if form.cleaned_data["photo"]:
                Attachment.objects.create(
                    ticket=t,
                    uploader=request.user,
                    image=form.cleaned_data["photo"],
                    label="Before",
                )
            Event.objects.create(ticket=t, actor=request.user, label="Report edited")
        return redirect("detail", pk=pk)
    return render(
        request,
        "form.html",
        {
            "heading": load_text(request)[0]["workflow"]["edit_ticket"]
            + " "
            + t.reference,
            "form": form,
        },
    )


@login_required
def ticket_action(request, pk, action):
    t = get_object_or_404(query(request.user), pk=pk)
    if action not in available(request.user, t):
        raise PermissionDenied
    form = ActionForm(
        request.POST if request.method == "POST" else None,
        request.FILES or None,
        action=action,
        ticket=t,
        initial={"assignee": t.assignee, "priority": t.priority, "due_at": t.due_at},
    )
    if request.method == "POST" and form.is_valid():
        try:
            transition(request.user, pk, action, form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Ticket updated.")
            return redirect("detail", pk=pk)
    return render(
        request,
        "form.html",
        {
            "heading": LABELS[action],
            "subtitle": t.reference + " · " + t.title,
            "form": form,
            "submit": "Confirm",
        },
    )


@login_required
def photo(request, pk):
    p = get_object_or_404(
        Attachment.objects.filter(ticket__in=visible(request.user)), pk=pk
    )
    try:
        result = FileResponse(
            p.image.open("rb"), content_type="image/jpeg", filename="fixnest-photo.jpg"
        )
    except FileNotFoundError:
        raise Http404
    result["Cache-Control"] = "private, no-store"
    return result


@roles(R.MANAGER)
def units(request):
    qs = Unit.objects.filter(building__staff=request.user).select_related("building")
    kind = request.GET.get("kind", "")
    occupied = current_occupancies()
    if kind == "occupied":
        qs = qs.filter(active=True, occupancies__in=occupied).distinct()
    if kind == "vacant":
        qs = qs.filter(active=True).exclude(occupancies__in=occupied)
    if kind == "archived":
        qs = qs.filter(active=False)
    term = request.GET.get("q", "").strip()[:80]
    if term:
        qs = qs.filter(Q(number__icontains=term) | Q(building__name__icontains=term))
    b = request.GET.get("building", "")
    if b.isascii() and b.isdigit() and len(b) < 18:
        qs = qs.filter(building_id=int(b))
    floor = request.GET.get("floor", "").strip()
    if floor.lstrip("-").isascii() and floor.lstrip("-").isdigit() and len(floor) < 5:
        qs = qs.filter(floor=int(floor))
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    from django.db.models import Prefetch

    rows = list(
        Unit.objects.filter(pk__in=[u.pk for u in page])
        .select_related("building")
        .prefetch_related(
            Prefetch(
                "occupancies",
                queryset=occupied.select_related("resident"),
                to_attr="current_people",
            )
        )
    )
    return render(
        request,
        "units.html",
        {
            "rows": rows,
            "page_obj": page,
            "kind": kind,
            "buildings": request.user.buildings.all(),
        },
    )


@roles(R.MANAGER)
def unit_form(request, pk=None):
    unit = get_object_or_404(Unit, pk=pk, building__staff=request.user) if pk else None
    form = UnitForm(request.POST or None, instance=unit, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                if pk:
                    Unit.objects.select_for_update().get(pk=pk)
                if (
                    unit
                    and not form.cleaned_data["active"]
                    and current_occupancies().filter(unit_id=pk).exists()
                ):
                    raise ValidationError(
                        "Move out or transfer residents before archiving."
                    )
                form.save()
        except (IntegrityError, ValidationError):
            form.add_error(
                None,
                "Unit number already exists or the unit still has an active resident.",
            )
        else:
            return redirect("units")
    return render(
        request,
        "form.html",
        {"heading": "Edit unit" if unit else "Add unit", "form": form},
    )


def managed_people(user):
    scoped = User.objects.filter(
        role__in=[R.RESIDENT, R.TECH], buildings__in=user.buildings.all()
    )
    return scoped.exclude(
        pk__in=User.buildings.through.objects.exclude(
            building__in=user.buildings.all()
        ).values("user_id")
    ).distinct()


@roles(R.MANAGER)
def assign_unit(request, pk):
    unit = get_object_or_404(Unit, pk=pk, active=True, building__staff=request.user)
    scope = managed_people(request.user).filter(
        is_active=True, role=R.RESIDENT, buildings=unit.building
    )
    form = ResidentAssignment(request.POST or None, users=scope)
    if request.method == "POST" and form.is_valid():
        try:
            change_occupancy(request.user, form.cleaned_data["resident"], unit)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Occupancy updated.")
            return redirect("units")
    return render(
        request,
        "form.html",
        {
            "heading": "Assign or transfer resident",
            "subtitle": str(unit)
            + " · "
            + load_text(request)[0]["workflow"]["occupancy_effective"],
            "form": form,
        },
    )


@require_POST
@roles(R.MANAGER)
def move_out(request, pk):
    occ = get_object_or_404(
        current_occupancies(), pk=pk, unit__building__staff=request.user
    )
    try:
        with transaction.atomic():
            User.objects.select_for_update().get(pk=occ.resident_id)
            if not current_occupancies().filter(pk=pk).exists():
                raise ValidationError("That occupancy already changed.")
            change_occupancy(request.user, occ.resident)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, "Move-out recorded.")
    return redirect("units")


@roles(R.MANAGER)
def people(request):
    page = Paginator(
        managed_people(request.user)
        .prefetch_related("buildings")
        .order_by("first_name", "pk"),
        20,
    ).get_page(request.GET.get("page"))
    return render(request, "people.html", {"page_obj": page, "people": page})


def send_invite(request, person):
    url = request.build_absolute_uri(reverse("login"))
    copy = load_text(request)[0]["account_email"]
    subject = copy["invitation_subject"]
    try:
        with transaction.atomic():
            person = User.objects.select_for_update().get(pk=person.pk)
            if not person.is_active or (
                person.has_usable_password() and not person.must_change_password
            ):
                raise PermissionDenied
            password = secrets.token_urlsafe(18)
            person.set_password(password)
            person.must_change_password = True
            person.save(update_fields=["password", "must_change_password"])
            context = {
                "person": person,
                "manager": request.user,
                "buildings": ", ".join(person.buildings.values_list("name", flat=True)),
                "intro": copy["invitation_intro"],
                "login_url": url,
                "password": password,
            }
            body = render_to_string("email/account_invitation.txt", context).strip()
            html = render_to_string("email/account_invitation.html", context)
            if (
                send_mail(
                    " ".join(subject.splitlines()),
                    body,
                    None,
                    [person.email],
                    html_message=html,
                )
                != 1
            ):
                raise OSError("Email backend did not accept the message")
    except (OSError, ValueError):
        log.warning("FixNest credential email failed for account id %s", person.pk)
        messages.warning(
            request, "Account saved. Email delivery failed. Retry from People."
        )
    else:
        messages.success(request, "Login credentials sent.")


class AccountLoginView(LoginView):
    def get_success_url(self):
        if self.request.user.must_change_password:
            return reverse("password_change")
        return super().get_success_url()


def create_invited_person(data, role):
    person = User.objects.create_user(
        username="FN-" + uuid.uuid4().hex[:16].upper(),
        email=data["email"],
        first_name=data["name"],
        role=role,
        specialty=data.get("specialty", ""),
    )
    person.buildings.add(data["building"])
    return person


@roles(R.MANAGER)
def invite(request):
    form = InviteForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            with transaction.atomic():
                p = create_invited_person(d, d["role"])
        except IntegrityError:
            form.add_error("email", "An account already uses this email.")
        else:
            send_invite(request, p)
            return redirect("people")
    return render(
        request,
        "form.html",
        {
            "heading": "Invite a team member or resident",
            "form": form,
            "submit": "Send invitation",
        },
    )


def save_profile_image(profile, field, upload, files):
    if not upload:
        return
    image = getattr(profile, field)
    old_name = image.name
    image.save("photo.jpg", upload, save=False)
    files.callback(image.storage.delete, image.name)
    if old_name:
        transaction.on_commit(partial(image.storage.delete, old_name))


@sensitive_post_parameters()
@roles(R.MANAGER)
@never_cache
def add_person(request, role):
    form_class = ResidentProfileForm if role == R.RESIDENT else TechnicianProfileForm
    form = form_class(
        request.POST if request.method == "POST" else None,
        request.FILES or None,
        user=request.user,
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            with ExitStack() as files:
                with transaction.atomic():
                    person = create_invited_person(data, role)
                    profile = PersonProfile(
                        user=person,
                        phone=data["phone"],
                        emergency_name=data["emergency_name"],
                        emergency_phone=data["emergency_phone"],
                        document_number=data["document_number"],
                    )
                    if role == R.RESIDENT:
                        profile.present_address = data["present_address"]
                        profile.permanent_address = data["permanent_address"]
                        profile.household_size = data["household_size"]
                        profile.document_type = data["document_type"]
                        if data["unit"]:
                            change_occupancy(request.user, person, data["unit"])
                    else:
                        profile.experience_years = data["experience_years"]
                        if data["document_number"] or data["document_photo"]:
                            profile.document_type = PersonProfile.Document.NID
                    save_profile_image(profile, "portrait", data["portrait"], files)
                    save_profile_image(
                        profile, "document_photo", data["document_photo"], files
                    )
                    profile.save()
                files.pop_all()
        except IntegrityError:
            if not User.objects.filter(
                Q(email__iexact=data["email"])
                | Q(username="FN-" + uuid.uuid4().hex[:16].upper())
            ).exists():
                raise
            form.add_error("email", "An account already uses this email.")
        else:
            send_invite(request, person)
            return redirect("person_profile", pk=person.pk)
    return render(
        request, "person_add.html", {"form": form, "role_label": R(role).label}
    )


@roles(R.MANAGER)
@never_cache
def person_profile(request, pk):
    person = get_object_or_404(
        managed_people(request.user).select_related("person_profile"), pk=pk
    )
    profile = getattr(person, "person_profile", None)
    return render(
        request,
        "person_profile.html",
        {
            "person": person,
            "profile": profile,
            "occupancy": current_occupancies()
            .filter(resident=person, unit__building__staff=request.user)
            .select_related("unit__building")
            .first(),
            "document_requests": person.document_requests.select_related(
                "requested_by"
            ),
            "request_form": DocumentRequestForm(person=person, profile=profile),
        },
    )


@roles(R.MANAGER)
@require_POST
@never_cache
def request_document(request, pk):
    with transaction.atomic():
        person = get_object_or_404(
            User.objects.select_for_update(),
            pk=pk,
            pk__in=managed_people(request.user).filter(is_active=True).values("pk"),
        )
        form = DocumentRequestForm(
            request.POST, person=person, profile=getattr(person, "person_profile", None)
        )
        if form.is_valid():
            DocumentRequest.objects.get_or_create(
                person=person,
                item=form.cleaned_data["item"],
                submitted_at=None,
                defaults={
                    "requested_by": request.user,
                    "note": form.cleaned_data["note"],
                },
            )
            messages.success(
                request, "The document request is visible on their profile."
            )
        else:
            messages.error(
                request,
                "Choose a missing item without a pending request and keep instructions under 400 characters.",
            )
    return redirect("person_profile", pk=pk)


@login_required
@never_cache
def my_profile(request):
    person = request.user
    return render(
        request,
        "person_profile.html",
        {
            "person": person,
            "profile": getattr(person, "person_profile", None),
            "own_profile": True,
            "occupancy": current_occupancies()
            .filter(resident=person)
            .select_related("unit__building")
            .first(),
            "document_requests": person.document_requests.select_related(
                "requested_by"
            ),
        },
    )


@sensitive_post_parameters()
@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def edit_my_profile(request):
    person = request.user
    profile = getattr(person, "person_profile", None) or PersonProfile(user=person)
    if request.method == "GET":
        form = SelfProfileForm(instance=profile, person=person)
    else:
        with ExitStack() as files:
            with transaction.atomic():
                person = User.objects.select_for_update().get(pk=person.pk)
                profile = getattr(person, "person_profile", None) or PersonProfile(
                    user=person
                )
                form = SelfProfileForm(
                    request.POST, request.FILES, instance=profile, person=person
                )
                if form.is_valid():
                    data = form.cleaned_data
                    person.first_name = data["first_name"]
                    person.last_name = data["last_name"]
                    person.specialty = data.get("specialty", person.specialty)
                    person.save(update_fields=["first_name", "last_name", "specialty"])
                    if person.role == R.TECH and (
                        data["document_number"] or data.get("document_upload")
                    ):
                        profile.document_type = PersonProfile.Document.NID
                    save_profile_image(
                        profile, "portrait", data.get("portrait_upload"), files
                    )
                    save_profile_image(
                        profile, "document_photo", data.get("document_upload"), files
                    )
                    profile.save()
                    provided = [
                        key
                        for key in DocumentRequest.Item.values
                        if getattr(profile, key)
                    ]
                    person.document_requests.filter(
                        item__in=provided, submitted_at__isnull=True
                    ).update(submitted_at=timezone.now())
            files.pop_all()
        if form.is_valid():
            messages.success(request, "Your profile has been saved.")
            return redirect("my_profile")
    return render(
        request,
        "profile_edit.html",
        {
            "form": form,
            "pending": person.document_requests.filter(submitted_at__isnull=True),
        },
    )


@roles(R.MANAGER)
@never_cache
def profile_image(request, pk, kind):
    profile = get_object_or_404(
        PersonProfile, user__in=managed_people(request.user), user_id=pk
    )
    return serve_profile_image(profile, kind)


@login_required
@never_cache
def my_profile_image(request, kind):
    profile = get_object_or_404(PersonProfile, user=request.user)
    return serve_profile_image(profile, kind)


def serve_profile_image(profile, kind):
    if kind not in ("portrait", "document_photo") or not (
        photo := getattr(profile, kind)
    ):
        raise Http404
    try:
        return FileResponse(
            photo.open("rb"), content_type="image/jpeg", filename=kind + ".jpg"
        )
    except FileNotFoundError:
        raise Http404


class ActivateView(PasswordResetConfirmView):
    template_name = "activate.html"
    success_url = "/login/"

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        return (
            user if user and user.is_active and not user.has_usable_password() else None
        )


@require_POST
@roles(R.MANAGER)
def person_action(request, pk, action):
    p = get_object_or_404(managed_people(request.user), pk=pk)
    if (
        action == "resend"
        and p.is_active
        and (p.must_change_password or not p.has_usable_password())
    ):
        send_invite(request, p)
    elif action == "disable" and p.is_active:
        with transaction.atomic():
            p = User.objects.select_for_update().get(pk=pk)
            if p.assigned.filter(status__in=ACTIVE).exists():
                messages.error(request, "Reassign active jobs first.")
            else:
                p.is_active = False
                p.save(update_fields=["is_active"])
                messages.success(
                    request, "Access disabled; occupancy records were not changed."
                )
    elif action == "enable" and not p.is_active:
        p.is_active = True
        p.save(update_fields=["is_active"])
        messages.success(request, "Access restored.")
    else:
        raise PermissionDenied
    return redirect("people")


@login_required
def notifications(request):
    page = Paginator(request.user.notices.all(), 50).get_page(request.GET.get("page"))
    return render(request, "notifications.html", {"notices": page, "page_obj": page})


@require_POST
@login_required
def read_notice(request, pk):
    n = get_object_or_404(request.user.notices, pk=pk)
    n.read = True
    n.save(update_fields=["read"])
    return (
        redirect("detail", pk=n.ticket_id)
        if visible(request.user).filter(pk=n.ticket_id).exists()
        else redirect("notifications")
    )


@roles(R.MANAGER)
def reports(request):
    qs = visible(request.user)
    from django.utils.dateparse import parse_date

    start = end = None
    try:
        start = parse_date(request.GET.get("start", ""))
        end = parse_date(request.GET.get("end", ""))
    except ValueError:
        pass
    if start:
        qs = qs.filter(created_at__date__gte=start)
    if end:
        qs = qs.filter(created_at__date__lte=end)
    by_category = (
        qs.values("category__name")
        .annotate(
            total=Count("id"),
            closed=Count("id", filter=Q(status=S.CLOSED)),
            reopened=Count("id", filter=Q(status=S.REOPENED)),
        )
        .order_by("-total")
    )
    by_building = (
        qs.values("unit__building__name").annotate(total=Count("id")).order_by("-total")
    )
    duration = ExpressionWrapper(
        F("resolved_at") - F("created_at"), output_field=DurationField()
    )
    avg = qs.filter(resolved_at__isnull=False).aggregate(avg=Avg(duration))["avg"]
    return render(
        request,
        "reports.html",
        {
            "by_category": by_category,
            "by_building": by_building,
            "avg_hours": round(avg.total_seconds() / 3600, 1) if avg else None,
        },
    )
