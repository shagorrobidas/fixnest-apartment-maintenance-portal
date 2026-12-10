import hashlib

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import AnnouncementForm
from .models import Announcement, NoticeDraft, NoticeTemplate, User
from .services import current_occupancies
from .views import roles


def notice_form(manager, *, data=None, initial=None, partial=False):
    buildings = manager.buildings.all()
    people = User.objects.filter(
        is_active=True,
        buildings__in=buildings,
        role__in=[User.Role.RESIDENT, User.Role.TECH],
    ).distinct()
    if initial is None and data is None:
        names = list(buildings.values_list("name", flat=True)[:2])
        initial = {"issuing_office": names[0]} if len(names) == 1 else {}
    return AnnouncementForm(
        data, initial=initial, recipients=people, buildings=buildings, partial=partial
    )


def resolve_audience(form):
    data = form.cleaned_data
    people = form.fields["person"].queryset
    audience = data["audience"]
    if audience == "individual":
        people = people.filter(pk=data["person"].pk)
        label = str(data["person"])
    else:
        label = dict(form.fields["audience"].choices)[audience]
        if audience != "all":
            people = people.filter(role=audience)
    building = data.get("building")
    if audience == "all" and (data["block"] or data["floor"] is not None):
        label = "সংশ্লিষ্ট বাসিন্দা"
    if building:
        people = people.filter(buildings=building)
        label += f" · {building}"
    if data["block"] or data["floor"] is not None:
        occupancies = current_occupancies().filter(
            unit__building=building, unit__active=True
        )
        if data["block"]:
            occupancies = occupancies.filter(unit__block=data["block"])
            label += f" · ব্লক {data['block']}"
        if data["floor"] is not None:
            occupancies = occupancies.filter(unit__floor=data["floor"])
            label += f" · তলা {data['floor']}"
        people = people.filter(
            role=User.Role.RESIDENT, pk__in=occupancies.values("resident_id")
        )
    return list(people.order_by("first_name", "pk")), label


def prepare_notice(form, author, label):
    notice = form.save(commit=False)
    notice.author = author
    notice.signed_by = str(author)
    notice.addressee = label
    now = timezone.now()
    notice.publish_at = max(notice.publish_at or now, now)
    return notice


def audience_digest(people):
    ids = ",".join(str(pk) for pk in sorted(person.pk for person in people))
    return hashlib.sha256(ids.encode()).hexdigest()


def publish(request, notice, people):
    notice.save()
    notice.recipients.add(notice.author_id, *(person.pk for person in people))
    if notice.publish_at > timezone.now():
        messages.success(
            request, "নোটিশের প্রকাশ নির্ধারিত হয়েছে। সময়সূচি খসড়া ও আর্কাইভ পাতায় দেখা যাবে।"
        )
    else:
        messages.success(request, "নোটিশ প্রকাশিত হয়েছে।")


@roles(User.Role.MANAGER)
@transaction.atomic
def compose(request, pk=None):
    draft = None
    if pk is not None:
        draft = get_object_or_404(
            NoticeDraft.objects.select_for_update(), pk=pk, author=request.user
        )
    intent = request.POST.get("intent", "publish")
    form = notice_form(
        request.user,
        data=request.POST if request.method == "POST" else None,
        initial=draft.data if draft else None,
        partial=intent == "draft",
    )
    if request.method == "POST" and form.is_valid():
        if draft and request.POST.get("revision") != str(draft.revision):
            messages.warning(
                request, "অন্য ট্যাবে খসড়াটি বদলেছে। সর্বশেষ সংস্করণটি দেখে আবার সম্পাদনা করুন।"
            )
            return redirect("notice_edit", pk=draft.pk)
        elif intent not in ("draft", "preview", "publish"):
            return HttpResponseBadRequest()
        else:
            people, label = ([], "") if intent == "draft" else resolve_audience(form)
            if intent != "draft" and not people:
                form.add_error("audience", "নির্বাচিত পরিসরে কোনো সক্রিয় প্রাপক নেই।")
            elif intent == "publish":
                publish(request, prepare_notice(form, request.user, label), people)
                if draft:
                    draft.delete()
                return redirect("dashboard")
            else:
                if draft is None:
                    draft = NoticeDraft(author=request.user)
                else:
                    draft.revision += 1
                draft.data = {
                    name: request.POST[name]
                    for name in form.fields
                    if name in request.POST
                }
                draft.data["message"] = form.cleaned_data["message"]
                draft.save()
                if intent == "draft":
                    messages.success(request, "ব্যক্তিগত খসড়া সেভ হয়েছে।")
                    return redirect("notice_library")
                token = signing.dumps(
                    [draft.pk, draft.revision, audience_digest(people)],
                    salt="notice-preview",
                )
                return render(
                    request,
                    "notice_preview.html",
                    {
                        "notice": prepare_notice(form, request.user, label),
                        "people": people,
                        "draft": draft,
                        "preview_token": token,
                    },
                )
    return render(
        request,
        "announcement_form.html",
        {
            "form": form,
            "draft": draft,
            "notice_templates": list(
                NoticeTemplate.objects.order_by("pk").values("title", "message")
            ),
        },
    )


@roles(User.Role.MANAGER)
@require_POST
@transaction.atomic
def confirm(request, pk):
    draft = get_object_or_404(
        NoticeDraft.objects.select_for_update(), pk=pk, author=request.user
    )
    try:
        proof = signing.loads(
            request.POST.get("preview_token", ""), salt="notice-preview"
        )
    except signing.BadSignature:
        return HttpResponseBadRequest()
    form = notice_form(request.user, data=draft.data)
    if form.is_valid():
        people, label = resolve_audience(form)
        if people and proof == [draft.pk, draft.revision, audience_digest(people)]:
            publish(request, prepare_notice(form, request.user, label), people)
            draft.delete()
            return redirect("dashboard")
    messages.warning(request, "খসড়া, সময়সূচি বা প্রাপকের তালিকা বদলেছে। আবার প্রিভিউ দেখুন।")
    return redirect("notice_edit", pk=pk)


@login_required
def library(request):
    now = timezone.now()
    archive = request.user.dashboard_announcements.filter(
        expires_at__lte=now
    ).select_related("author")
    scheduled = request.user.posted_announcements.filter(publish_at__gt=now).order_by(
        "publish_at"
    )
    return render(
        request,
        "notice_library.html",
        {
            "archive": archive,
            "drafts": request.user.notice_drafts.all(),
            "scheduled": scheduled,
        },
    )


@login_required
@require_POST
def acknowledge(request, pk):
    notice = get_object_or_404(
        request.user.dashboard_announcements.active_at(timezone.now()),
        pk=pk,
        requires_ack=True,
    )
    if notice.author_id == request.user.pk:
        raise Http404
    notice.acknowledged_by.add(request.user)
    return redirect("dashboard")


@roles(User.Role.MANAGER)
def receipts(request, pk):
    notice = get_object_or_404(
        request.user.posted_announcements, pk=pk, requires_ack=True
    )
    people = (
        notice.recipients.exclude(pk=request.user.pk)
        .annotate(confirmed=Exists(notice.acknowledged_by.filter(pk=OuterRef("pk"))))
        .order_by("first_name", "pk")
    )
    return render(request, "notice_receipts.html", {"notice": notice, "people": people})
