from contextlib import ExitStack
from functools import partial
from uuid import uuid4
from html import unescape
import re

from django import forms
from django.contrib import messages
from django_ckeditor_5.widgets import CKEditor5Widget
from django.utils import timezone
from django.utils.html import strip_tags
from .templatetags.rental_text import clean_rich_text
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import BigIntegerField, Exists, F, OuterRef, Q
from django.db.models.functions import Cast
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    JsonResponse,
    StreamingHttpResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_POST,
    require_http_methods,
    require_safe,
)

from .forms import PhoneField, clean_photo
from .models import (
    ContactEnquiry,
    RentalListing,
    RentalPhoto,
    Unit,
    User,
    ViewingRequest,
)
from .services import current_occupancies
from .views import roles


def vacant_units():
    return Unit.objects.filter(active=True).exclude(
        pk__in=current_occupancies().values("unit_id")
    )


def published_listings():
    return RentalListing.objects.filter(
        published=True, unit__in=vacant_units()
    ).select_related("unit__building")


def managed_listings(user):
    return RentalListing.objects.filter(unit__building__staff=user).select_related(
        "unit__building"
    )


class GalleryInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class GalleryField(forms.FileField):
    def clean(self, value, initial=None):
        if len(value or []) > 8:
            raise forms.ValidationError("Choose up to eight gallery photos.")
        return [clean_photo(upload) for upload in value or []]


class ListingForm(forms.ModelForm):
    revision = forms.IntegerField(required=False, widget=forms.HiddenInput())
    gallery_uploads = GalleryField(
        label="Gallery photos",
        required=False,
        widget=GalleryInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        help_text="Up to eight photos in total, 5 MB each.",
    )
    remove_photos = forms.ModelMultipleChoiceField(
        label="Remove gallery photos",
        queryset=RentalPhoto.objects.none(),
        required=False,
        widget=forms.MultipleHiddenInput(),
    )

    photo_upload = forms.FileField(
        label="Apartment photo",
        required=False,
        help_text="JPEG, PNG or WebP, up to 5 MB.",
        widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )
    video_upload = forms.FileField(
        label="Video walkthrough",
        required=False,
        help_text="MP4, up to 50 MB.",
        widget=forms.FileInput(attrs={"accept": "video/mp4"}),
    )
    contact_phone = PhoneField(label="Contact phone")

    class Meta:
        model = RentalListing
        fields = [
            "unit",
            "title",
            "address",
            "description",
            "bedrooms",
            "bathrooms",
            "area_sqft",
            "available_from",
            "monthly_rent",
            "service_charge",
            "deposit",
            "amenities",
            "conditions",
            "contact_name",
            "contact_phone",
            "viewing_hours",
        ]
        labels = {
            "area_sqft": "Area (sq ft)",
            "monthly_rent": "Monthly rent (৳)",
            "service_charge": "Monthly service charge (৳)",
            "deposit": "Security deposit (৳)",
            "conditions": "Rental terms and conditions",
        }
        widgets = {
            "available_from": forms.DateInput(
                attrs={"type": "date"}, format="%Y-%m-%d"
            ),
            "amenities": forms.Textarea(attrs={"rows": 3}),
            "description": CKEditor5Widget(config_name="listing"),
            "conditions": CKEditor5Widget(config_name="listing"),
        }

    def __init__(self, *args, manager, saving_draft=False, **kwargs):
        super().__init__(*args, **kwargs)
        units = vacant_units().filter(building__staff=manager)
        if self.instance.pk:
            self.fields["revision"].required = True
            self.initial["revision"] = self.instance.version
            self.fields["remove_photos"].queryset = self.instance.gallery.all()
            units = units.filter(pk=self.instance.unit_id)
            self.fields["unit"].disabled = True
        else:
            units = units.exclude(
                pk__in=RentalListing.objects.filter(published=True).values("unit_id")
            )
        self.fields["unit"].queryset = units.select_related("building")
        for key in ("monthly_rent", "bathrooms", "area_sqft"):
            self.fields[key] = forms.IntegerField(
                label=self.fields[key].label,
                min_value=1,
                max_value=2147483647 if key != "bathrooms" else 32767,
            )

        if saving_draft:
            for key, field in self.fields.items():
                if key not in ("unit", "revision"):
                    field.required = False

    def clean(self):
        data = super().clean()
        for key in ("description", "conditions"):
            if key in data:
                data[key] = clean_rich_text(data[key])
                if (
                    self.fields[key].required
                    and not unescape(strip_tags(data[key])).strip()
                ):
                    self.add_error(key, "Enter text before publishing.")
        for key in ("service_charge", "deposit"):
            if key in data and data[key] is None:
                data[key] = 0
        if self.instance.pk:
            retained = self.instance.gallery.count() - len(
                data.get("remove_photos", [])
            )
            if retained + len(data.get("gallery_uploads", [])) > 8:
                self.add_error("gallery_uploads", "Keep up to eight gallery photos.")
        return data

    def clean_photo_upload(self):
        return clean_photo(self.cleaned_data["photo_upload"])

    def clean_video_upload(self):
        file = self.cleaned_data["video_upload"]
        if file:
            header = file.read(12)
            file.seek(0)
            if (
                file.size > 50 * 1024 * 1024
                or header[4:8] != b"ftyp"
                or not file.name.lower().endswith(".mp4")
            ):
                raise forms.ValidationError("Choose an MP4 video up to 50 MB.")
        return file

    def sections(self):
        groups = [
            (
                "Apartment",
                (
                    "unit",
                    "title",
                    "address",
                    "description",
                    "bedrooms",
                    "bathrooms",
                    "area_sqft",
                    "amenities",
                ),
            ),
            (
                "Rent and availability",
                (
                    "available_from",
                    "monthly_rent",
                    "service_charge",
                    "deposit",
                    "conditions",
                ),
            ),
            ("Photos and video", ("photo_upload", "gallery_uploads", "video_upload")),
            ("Viewing and contact", ("contact_name", "contact_phone", "viewing_hours")),
        ]
        return [(title, [self[key] for key in keys]) for title, keys in groups]


class FAQForm(forms.Form):
    question = forms.CharField(max_length=180)
    answer = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))


FAQSet = forms.formset_factory(
    FAQForm, extra=1, max_num=20, validate_max=True, absolute_max=21, can_delete=True
)


class BoardFilters(forms.Form):
    q = forms.CharField(
        required=False,
        max_length=120,
        label="Building or location",
        widget=forms.TextInput(attrs={"placeholder": "Area or building"}),
    )
    budget = forms.IntegerField(
        required=False,
        min_value=0,
        max_value=4294967294,
        label="Monthly budget (৳)",
        widget=forms.NumberInput(attrs={"placeholder": "No maximum"}),
    )
    beds = forms.IntegerField(
        required=False,
        min_value=0,
        max_value=32767,
        label="Minimum bedrooms",
        widget=forms.NumberInput(attrs={"placeholder": "Any number"}),
    )
    move_in = forms.DateField(
        required=False,
        label="Move in by",
        widget=forms.DateInput(attrs={"type": "date"}),
    )


@require_GET
def board(request):
    qs = published_listings().prefetch_related("gallery")
    filters = BoardFilters(request.GET)
    if filters.is_valid():
        values = filters.cleaned_data
        if values["q"]:
            term = values["q"].strip()
            qs = qs.filter(
                Q(title__icontains=term)
                | Q(address__icontains=term)
                | Q(unit__building__name__icontains=term)
            )
        if values["budget"] is not None:
            qs = qs.filter(monthly_rent__lte=values["budget"] - F("service_charge"))
        if values["beds"] is not None:
            qs = qs.filter(bedrooms__gte=values["beds"])
        if values["move_in"]:
            qs = qs.filter(available_from__lte=values["move_in"])
    else:
        qs = qs.none()
    sort = request.GET.get("sort")
    if sort == "rent":
        qs = qs.alias(
            total_rent=Cast("monthly_rent", BigIntegerField()) + F("service_charge")
        ).order_by("total_rent", "pk")
    elif sort == "available":
        qs = qs.order_by("available_from", "pk")
    else:
        sort = "newest"
    page = Paginator(qs, 12).get_page(request.GET.get("page"))
    has_filters = any(request.GET.get(key) for key in filters.fields)
    return render(
        request,
        "rentals/board.html",
        {
            "page_obj": page,
            "filters": filters,
            "sort": sort,
            "has_filters": has_filters,
        },
    )


class ContactEnquiryForm(forms.ModelForm):
    class Meta:
        model = ContactEnquiry
        fields = ["name", "email", "message"]
        labels = {
            "name": "Your name",
            "email": "Email address",
            "message": "Your message",
        }
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "name"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
            "message": forms.Textarea(attrs={"rows": 4}),
        }


@require_http_methods(["GET", "POST"])
def contacts(request):
    form = ContactEnquiryForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(
            request,
            "Your message has been received by the FixNest administration team.",
        )
        return redirect("rental_contacts")
    listings = published_listings().order_by(
        "unit__building__name", "unit__number", "pk"
    )
    page = Paginator(listings, 12).get_page(request.GET.get("page"))
    return render(
        request, "rentals/contacts.html", {"page_obj": page, "enquiry_form": form}
    )


@roles(User.Role.MANAGER)
@require_GET
def manage(request):
    listings = managed_listings(request.user).annotate(
        is_listed=Exists(published_listings().filter(pk=OuterRef("pk")))
    )
    page = Paginator(listings, 20).get_page(request.GET.get("page"))
    return render(request, "rentals/manage.html", {"page_obj": page})


class ViewingForm(forms.ModelForm):
    phone = PhoneField(label="Contact phone")

    class Meta:
        model = ViewingRequest
        fields = ["name", "phone", "preferred_at"]
        labels = {"preferred_at": "Preferred date and time (Dhaka)"}
        widgets = {
            "preferred_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            )
        }

    def clean_preferred_at(self):
        value = self.cleaned_data["preferred_at"]
        if value <= timezone.now():
            raise forms.ValidationError("Choose a future viewing time.")
        return value


@require_http_methods(["GET", "POST"])
@never_cache
def detail(request, pk):
    listing = get_object_or_404(published_listings(), pk=pk)
    can_manage = (
        request.user.is_authenticated
        and request.user.role == User.Role.MANAGER
        and request.user.buildings.filter(pk=listing.unit.building_id).exists()
    )
    form = ViewingForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            listing = get_object_or_404(published_listings().select_for_update(), pk=pk)
            ViewingRequest.objects.get_or_create(
                listing=listing,
                phone=form.cleaned_data["phone"],
                preferred_at=form.cleaned_data["preferred_at"],
                defaults={"name": form.cleaned_data["name"]},
            )
        messages.success(
            request, "Viewing requested. The manager can contact you to confirm."
        )
        return redirect("rental_detail", pk=pk)
    return render(
        request,
        "rentals/detail.html",
        {"listing": listing, "can_manage": can_manage, "viewing_form": form},
    )


@roles(User.Role.MANAGER)
@never_cache
def preview(request, pk):
    listing = get_object_or_404(managed_listings(request.user), pk=pk, draft=True)
    return render(
        request,
        "rentals/detail.html",
        {"listing": listing, "preview": True, "can_manage": True},
    )


@roles(User.Role.MANAGER)
@require_http_methods(["GET", "POST"])
@never_cache
def viewings(request, pk):
    listing = get_object_or_404(managed_listings(request.user), pk=pk)
    if request.method == "POST":
        status = request.POST.get("status")
        visit_id = request.POST.get("visit", "")
        if (
            status
            not in (ViewingRequest.Status.CONFIRMED, ViewingRequest.Status.DECLINED)
            or not visit_id.isascii()
            or not visit_id.isdigit()
            or len(visit_id) > 18
        ):
            return HttpResponse(status=400)
        visit = get_object_or_404(listing.viewings, pk=int(visit_id))
        listing.viewings.filter(
            pk=visit.pk, status=ViewingRequest.Status.PENDING
        ).update(status=status)
        return redirect("rental_viewings", pk=pk)
    page = Paginator(listing.viewings.all(), 20).get_page(request.GET.get("page"))
    return render(
        request, "rentals/viewings.html", {"listing": listing, "page_obj": page}
    )


@roles(User.Role.MANAGER)
@require_POST
def inline_upload(request):
    return JsonResponse(
        {"error": {"message": "Use the apartment gallery to attach images."}},
        status=400,
    )


@roles(User.Role.MANAGER)
@require_http_methods(["GET", "POST"])
def editor(request, pk=None):
    editable = managed_listings(request.user).filter(Q(published=True) | Q(draft=True))
    listing = get_object_or_404(editable, pk=pk) if pk else RentalListing()
    draft = request.POST.get("intent") in ("draft", "preview") and (
        not pk or listing.draft
    )
    data = request.POST if request.method == "POST" else None
    form = ListingForm(
        data,
        request.FILES or None,
        instance=listing,
        manager=request.user,
        saving_draft=draft,
    )
    faqs = FAQSet(data, initial=listing.faqs, prefix="faq")
    if draft:
        for faq in faqs:
            faq.fields["question"].required = faq.fields["answer"].required = False
    if request.method == "POST" and all([form.is_valid(), faqs.is_valid()]):
        unit = form.cleaned_data["unit"]
        try:
            with ExitStack() as cleanup:
                with transaction.atomic():
                    locked = get_object_or_404(
                        Unit.objects.select_for_update(),
                        pk=unit.pk,
                        building__staff=request.user,
                    )
                    if not vacant_units().filter(pk=locked.pk).exists():
                        raise forms.ValidationError("This unit is no longer available.")
                    if pk:
                        current = get_object_or_404(editable.select_for_update(), pk=pk)
                        if current.version != form.cleaned_data["revision"]:
                            different = [
                                form.fields[name].label
                                or name.replace("_", " ").title()
                                for name in ListingForm.Meta.fields
                                if getattr(current, name) != getattr(listing, name)
                            ]
                            form.conflicting_fields = different
                            raise forms.ValidationError(
                                "This listing changed after you opened it. Reload the saved version before editing again."
                            )
                        listing.version = current.version + 1
                        listing.cover, listing.video = (
                            current.cover.name,
                            current.video.name,
                        )
                    else:
                        listing.posted_by = request.user
                    if (
                        RentalListing.objects.filter(unit=locked, published=True)
                        .exclude(pk=listing.pk)
                        .exists()
                    ):
                        raise forms.ValidationError(
                            "This unit already has a published listing."
                        )
                    listing.published = not draft
                    listing.draft = draft
                    listing.faqs = [
                        {"question": row["question"], "answer": row["answer"]}
                        for row in faqs.cleaned_data
                        if row and not row.get("DELETE")
                    ]
                    for field, key, filename in [
                        ("cover", "photo_upload", "apartment.jpg"),
                        ("video", "video_upload", "tour.mp4"),
                    ]:
                        upload = form.cleaned_data[key]
                        if upload:
                            media = getattr(listing, field)
                            old = media.name
                            media.save(filename, upload, save=False)
                            cleanup.callback(media.storage.delete, media.name)
                            if old:
                                transaction.on_commit(
                                    partial(media.storage.delete, old)
                                )
                    listing.save()
                    if form.cleaned_data["remove_photos"]:
                        form.cleaned_data["remove_photos"].delete()
                    for upload in form.cleaned_data["gallery_uploads"]:
                        photo = RentalPhoto(listing=listing)
                        photo.image.save(uuid4().hex + ".jpg", upload, save=False)
                        cleanup.callback(photo.image.storage.delete, photo.image.name)
                        photo.save()
                cleanup.pop_all()
        except forms.ValidationError as exc:
            form.add_error(None, exc)
        except IntegrityError:
            if (
                not RentalListing.objects.filter(unit=unit, published=True)
                .exclude(pk=pk)
                .exists()
            ):
                raise
            form.add_error("unit", "This unit already has a published listing.")
        else:
            if draft:
                return redirect(
                    "rental_preview"
                    if request.POST.get("intent") == "preview"
                    else "rental_edit",
                    pk=listing.pk,
                )
            return redirect("rental_detail", pk=listing.pk)
    return render(
        request, "rentals/editor.html", {"form": form, "faqs": faqs, "listing": listing}
    )


@roles(User.Role.MANAGER)
@require_POST
def withdraw(request, pk):
    listing = get_object_or_404(managed_listings(request.user), pk=pk)
    RentalListing.objects.filter(pk=listing.pk).update(
        published=False, draft=False, version=F("version") + 1
    )
    messages.success(request, "Listing withdrawn from the To-Let board.")
    return redirect("rental_manage")


@never_cache
@require_safe
def media(request, pk, kind, photo_id=None, draft_preview=False):
    if draft_preview:
        if not request.user.is_authenticated or request.user.role != User.Role.MANAGER:
            raise Http404
        listing = get_object_or_404(managed_listings(request.user), pk=pk, draft=True)
    else:
        listing = get_object_or_404(published_listings(), pk=pk)
    if photo_id is not None:
        file, mime = get_object_or_404(listing.gallery, pk=photo_id).image, "image/jpeg"
    elif kind == "photo":
        file, mime = listing.cover, "image/jpeg"
    elif kind == "video":
        file, mime = listing.video, "video/mp4"
    else:
        raise Http404
    if not file:
        raise Http404
    try:
        if kind == "video" and request.headers.get("Range"):
            return video_range(file, request.headers["Range"])
        response = FileResponse(file.open("rb"), content_type=mime)
        if kind == "video":
            response["Accept-Ranges"] = "bytes"
        return response
    except FileNotFoundError:
        raise Http404


def video_range(file, header):
    size = file.size
    match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", header)
    if match and any(match.groups()):
        first, last = match.groups()
        start = int(first) if first else max(0, size - int(last))
        end = min(int(last), size - 1) if first and last else size - 1
        if start <= end:

            def chunks():
                with file.open("rb") as source:
                    source.seek(start)
                    remaining = end - start + 1
                    while remaining:
                        chunk = source.read(min(65536, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        yield chunk

            return StreamingHttpResponse(
                chunks(),
                status=206,
                content_type="video/mp4",
                headers={
                    "Accept-Ranges": "bytes",
                    "Content-Range": f"bytes {start}-{end}/{size}",
                    "Content-Length": str(end - start + 1),
                },
            )
    return HttpResponse(status=416, headers={"Content-Range": f"bytes */{size}"})
