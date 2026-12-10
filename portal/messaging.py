from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .models import DirectMessage, Ticket, User


def contacts_for(user):
    buildings = user.buildings.all()
    contacts = User.objects.filter(is_active=True, buildings__in=buildings).exclude(
        pk=user.pk
    )
    contacts = contacts.exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX)
    if user.role != User.Role.MANAGER:
        jobs = Ticket.objects.filter(
            unit__building__in=buildings,
            reporter__buildings=F("unit__building_id"),
            assignee__buildings=F("unit__building_id"),
        )
        if user.role == User.Role.RESIDENT:
            peers = jobs.filter(reporter=user).values("assignee_id")
            peer_role = User.Role.TECH
        else:
            peers = jobs.filter(assignee=user).values("reporter_id")
            peer_role = User.Role.RESIDENT
        contacts = contacts.filter(
            Q(role=User.Role.MANAGER) | Q(role=peer_role, pk__in=peers)
        )
    return contacts.distinct().order_by("first_name", "last_name", "username")


def thread_messages(user, person_id):
    return DirectMessage.objects.filter(
        Q(sender=user, recipient_id=person_id) | Q(sender_id=person_id, recipient=user)
    )


class ReplyForm(forms.ModelForm):
    class Meta:
        model = DirectMessage
        fields = ["body"]
        labels = {"body": "Message"}
        widgets = {
            "body": forms.Textarea(attrs={"rows": 2, "placeholder": "Write a message…"})
        }


class ContactChoice(forms.ModelChoiceField):
    def label_from_instance(self, person):
        return f"{person} ({person.get_role_display()} · {person.username})"


class ComposeForm(ReplyForm):
    recipient = ContactChoice(
        queryset=User.objects.none(), label="To", empty_label="Choose a person"
    )
    field_order = ["recipient", "body"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["recipient"].queryset = contacts_for(user)


def conversation_list(user, number):
    last = thread_messages(user, OuterRef("pk"))
    unread = user.received_messages.filter(sender_id=OuterRef("pk"), read=False)
    people = (
        User.objects.filter(Exists(last))
        .annotate(
            preview=Subquery(last.values("body")[:1]),
            last_sent=Subquery(last.values("created_at")[:1]),
            last_sender=Subquery(last.values("sender_id")[:1]),
            has_unread=Exists(unread),
        )
        .order_by("-last_sent", "pk")
    )
    return Paginator(people, 20).get_page(number)


@login_required
@never_cache
@require_GET
def inbox(request):
    page = conversation_list(request.user, request.GET.get("page"))
    return render(
        request,
        "messages/compose.html",
        {
            "page_obj": page,
            "threads": page,
            "inbox_view": True,
            "form": ComposeForm(user=request.user),
        },
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def compose(request):
    form = ComposeForm(
        request.POST if request.method == "POST" else None, user=request.user
    )
    if request.method == "POST" and form.is_valid():
        person = form.cleaned_data["recipient"]
        DirectMessage.objects.create(
            sender=request.user, recipient=person, body=form.cleaned_data["body"]
        )
        return redirect("conversation", person_id=person.pk)
    return render(
        request,
        "messages/compose.html",
        {
            "form": form,
            "threads": conversation_list(request.user, request.GET.get("list")),
        },
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def conversation(request, person_id):
    history = thread_messages(request.user, person_id)
    if not history.exists():
        raise Http404
    person = get_object_or_404(User, pk=person_id)
    can_reply = contacts_for(request.user).filter(pk=person_id).exists()
    form = ReplyForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if not can_reply:
            raise PermissionDenied
        if form.is_valid():
            DirectMessage.objects.create(
                sender=request.user, recipient=person, body=form.cleaned_data["body"]
            )
            return redirect("conversation", person_id=person.pk)

    page = Paginator(history, 30).get_page(request.GET.get("page"))
    entries = list(reversed(list(page.object_list)))
    unread_ids = [
        entry.pk
        for entry in entries
        if entry.recipient_id == request.user.pk and not entry.read
    ]
    if unread_ids:
        request.user.received_messages.filter(pk__in=unread_ids, read=False).update(
            read=True
        )
    return render(
        request,
        "messages/conversation.html",
        {
            "person": person,
            "entries": entries,
            "page_obj": page,
            "form": form,
            "can_reply": can_reply,
            "threads": conversation_list(request.user, request.GET.get("list")),
        },
    )
