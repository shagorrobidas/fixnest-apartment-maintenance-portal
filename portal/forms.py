from django.utils import timezone
import json
import re
from html import escape, unescape
from io import BytesIO
from django.utils.html import strip_tags
from django_ckeditor_5.widgets import CKEditor5Widget
from .templatetags.rental_text import clean_rich_text
from PIL import Image, ImageOps, UnidentifiedImageError
from django.contrib.auth.forms import PasswordChangeForm
from django import forms
from django.core.files.base import ContentFile
from .models import *


def clean_photo(file):
    if not file:
        return None
    if file.size > 5 * 1024 * 1024:
        raise forms.ValidationError("Choose an image under 5 MB.")
    try:
        with Image.open(file) as src:
            if (
                src.format not in ("JPEG", "PNG", "WEBP")
                or src.width * src.height > 16000000
            ):
                raise forms.ValidationError(
                    "Use JPEG, PNG or WebP, up to 16 megapixels."
                )
            im = ImageOps.exif_transpose(src).convert("RGB")
            im.thumbnail((1800, 1800))
            out = BytesIO()
            im.save(out, "JPEG", quality=87)
            return ContentFile(out.getvalue(), name="photo.jpg")
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, ValueError):
        raise forms.ValidationError("This file could not be read as an image.")


class TicketForm(forms.ModelForm):
    description = forms.CharField(
        widget=CKEditor5Widget(config_name="listing"), strip=True
    )

    photo = forms.FileField(
        required=False,
        widget=forms.ClearableFileInput(
            attrs={"accept": "image/jpeg,image/png,image/webp"}
        ),
    )

    class Meta:
        model = Ticket
        fields = ["category", "title", "description"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["category"].queryset = Category.objects.filter(active=True)
        if self.instance.pk:
            self.initial["description"] = self.instance.description_html or "<br>".join(
                escape(self.instance.description).splitlines()
            )

    def clean_description(self):
        html = clean_rich_text(self.cleaned_data["description"])
        with_breaks = re.sub(r"<br\s*/?>|</(?:p|li|h[234])>", "\n", html)
        text = unescape(strip_tags(with_breaks)).strip()
        if not text:
            raise forms.ValidationError("Describe the issue before submitting.")
        if len(text) > 3000:
            raise forms.ValidationError("Keep the description within 3000 characters.")
        self.instance.description_html = html
        return text

    def clean_photo(self):
        return clean_photo(self.cleaned_data.get("photo"))


class ActionForm(forms.Form):
    note = forms.CharField(
        required=False, max_length=1500, widget=forms.Textarea(attrs={"rows": 3})
    )
    assignee = forms.ModelChoiceField(queryset=User.objects.none(), required=False)
    priority = forms.ChoiceField(choices=Ticket.Priority.choices, required=False)
    due_at = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
        ),
    )
    photo = forms.FileField(
        required=False,
        widget=forms.ClearableFileInput(
            attrs={"accept": "image/jpeg,image/png,image/webp"}
        ),
    )

    def __init__(self, *a, action, ticket, **kw):
        super().__init__(*a, **kw)
        fields = {
            "assign": ["assignee", "priority", "due_at", "note"],
            "triage": ["priority", "due_at", "note"],
            "resolve": ["note", "photo"],
            "close": [],
            "start": [],
            "reopen": ["note"],
            "cancel": ["note"],
            "comment": ["note"],
            "internal": ["note"],
            "ask": ["note"],
            "reply": ["note"],
        }[action]
        for k in list(self.fields):
            if k not in fields:
                del self.fields[k]
        if "assignee" in fields:
            self.fields["assignee"].required = True
            self.fields["assignee"].queryset = User.objects.filter(
                role=User.Role.TECH, is_active=True, buildings=ticket.unit.building
            )
        if "priority" in fields:
            self.fields["priority"].required = True
        if action in (
            "resolve",
            "reopen",
            "cancel",
            "comment",
            "internal",
            "ask",
            "reply",
        ):
            self.fields["note"].required = True

    def clean_photo(self):
        return clean_photo(self.cleaned_data.get("photo"))


def configure_locations(form, buildings, *, notice):
    rows = list(
        BuildingLocation.objects.filter(building__in=buildings).values(
            "building_id", "block", "floor"
        )
    )
    building_field = form["building"]
    building_id = str(building_field.value() or "")
    selected = [row for row in rows if str(row["building_id"]) == building_id]
    block = form["block"].value() or ""
    blocks = sorted({row["block"] for row in selected if row["block"]})
    floors = sorted(
        {
            row["floor"]
            for row in selected
            if row["block"] == block or (notice and not block)
        }
    )
    form.fields["block"].choices = [("", "সকল ব্লক" if notice else "ব্লক নেই")] + [
        (v, v) for v in blocks
    ]
    form.fields["floor"].choices = [("", "সকল তলা" if notice else "তলা বেছে নিন")] + [
        (v, v) for v in floors
    ]
    form.fields["block"].widget.attrs.update(
        {
            "data-building-locations": json.dumps(rows, ensure_ascii=False),
            "data-all-blocks": "yes" if notice else "no",
        }
    )


class UnitForm(forms.ModelForm):
    block = forms.ChoiceField(required=False)
    floor = forms.TypedChoiceField(coerce=int)

    class Media:
        js = ("building-locations.js",)

    class Meta:
        model = Unit
        fields = ["building", "block", "number", "floor", "active"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["building"].queryset = user.buildings.all()
        if self.instance.pk:
            self.fields["building"].disabled = True
        configure_locations(self, self.fields["building"].queryset, notice=False)


class ResidentAssignment(forms.Form):
    resident = forms.ModelChoiceField(queryset=User.objects.none())

    def __init__(self, *a, users, **kw):
        super().__init__(*a, **kw)
        self.fields["resident"].queryset = users


class AccountForm(forms.Form):
    name = forms.CharField(max_length=120)
    email = forms.EmailField(max_length=150)
    building = forms.ModelChoiceField(queryset=Building.objects.none())

    def __init__(self, *a, user, **kw):
        super().__init__(*a, **kw)
        self.fields["building"].queryset = user.buildings.all()

    def clean_email(self):
        value = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=value).exists():
            raise forms.ValidationError("An account already uses this email.")
        return value


class InviteForm(AccountForm):
    role = forms.ChoiceField(
        choices=[(User.Role.RESIDENT, "Resident"), (User.Role.TECH, "Technician")]
    )
    specialty = forms.CharField(required=False, max_length=100)


class PhoneField(forms.RegexField):
    def __init__(self, **kwargs):
        super().__init__(
            r"^\+?[\d ()-]+$",
            max_length=32,
            widget=forms.TextInput(attrs={"type": "tel"}),
            error_messages={"invalid": "Enter a phone number with 7 to 15 digits."},
            **kwargs,
        )

    def clean(self, value):
        number = super().clean(value)
        if number and not 7 <= sum(char.isdecimal() for char in number) <= 15:
            raise forms.ValidationError(self.error_messages["invalid"])
        return number


class ProfilePhotoField(forms.FileField):
    def __init__(self, **kwargs):
        super().__init__(
            required=False,
            widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
            help_text="Optional. JPEG, PNG or WebP, up to 2.5 MB.",
            **kwargs,
        )

    def clean(self, value, initial=None):
        photo = super().clean(value, initial)
        if photo and photo.size > 5 * 1024 * 1024 // 2:
            raise forms.ValidationError("Choose an image up to 2.5 MB.")
        return clean_photo(photo)


class ProfileForm(AccountForm):
    phone = PhoneField(label="Phone number")
    emergency_name = forms.CharField(label="Emergency contact name", max_length=120)
    emergency_phone = PhoneField(label="Emergency contact phone")
    portrait = ProfilePhotoField(label="Profile photo")
    document_number = forms.CharField(
        label="Document number (optional)", max_length=40, required=False
    )
    document_photo = ProfilePhotoField(label="Document photo")

    def sections(self):
        fields = [
            (
                "Contact details",
                ["name", "email", "phone", "emergency_name", "emergency_phone"],
            ),
            (
                "Building and household",
                [
                    "building",
                    "unit",
                    "present_address",
                    "permanent_address",
                    "household_size",
                ],
            )
            if "unit" in self.fields
            else ("Work details", ["building", "specialty", "experience_years"]),
            (
                "Identification",
                ["document_type", "document_number", "document_photo", "portrait"],
            ),
        ]
        return [
            (label, [self[key] for key in keys if key in self.fields])
            for label, keys in fields
        ]


class ResidentProfileForm(ProfileForm):
    unit = forms.ModelChoiceField(
        queryset=Unit.objects.none(), required=False, label="Unit (optional)"
    )
    present_address = forms.CharField(
        max_length=500, widget=forms.Textarea(attrs={"rows": 2})
    )
    permanent_address = forms.CharField(
        max_length=500, widget=forms.Textarea(attrs={"rows": 2})
    )
    household_size = forms.IntegerField(
        label="Number of household members", min_value=1, max_value=32767
    )
    document_type = forms.ChoiceField(
        label="Document type",
        required=False,
        choices=[
            ("", "Choose if providing identification"),
            *PersonProfile.Document.choices,
        ],
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        self.fields["unit"].queryset = Unit.objects.filter(
            active=True, building__staff=user
        ).select_related("building")

    def clean(self):
        data = super().clean()
        unit = data.get("unit")
        if unit and unit.building != data.get("building"):
            self.add_error("unit", "Choose a unit in the selected building.")
        if (data.get("document_number") or data.get("document_photo")) and not data.get(
            "document_type"
        ):
            self.add_error(
                "document_type", "Choose NID or birth certificate for this document."
            )
        return data


class TechnicianProfileForm(ProfileForm):
    specialty = forms.CharField(label="Areas of expertise", max_length=100)
    experience_years = forms.IntegerField(
        label="Years of experience", min_value=0, max_value=100
    )
    document_number = forms.CharField(
        label="NID number (optional)", max_length=40, required=False
    )
    document_photo = ProfilePhotoField(label="NID photo")


class SelfProfileForm(forms.ModelForm):
    first_name = forms.CharField(max_length=150, label="Given name")
    last_name = forms.CharField(max_length=150, required=False, label="Family name")
    phone = PhoneField(required=False, label="Phone number")
    emergency_phone = PhoneField(required=False, label="Emergency contact phone")
    specialty = forms.CharField(
        max_length=100, required=False, label="Areas of expertise"
    )
    portrait_upload = ProfilePhotoField(label="Profile photo")
    document_upload = ProfilePhotoField(label="Identity document photo")

    class Meta:
        model = PersonProfile
        fields = [
            "first_name",
            "last_name",
            "phone",
            "emergency_name",
            "emergency_phone",
            "present_address",
            "permanent_address",
            "household_size",
            "specialty",
            "experience_years",
            "document_type",
            "document_number",
            "document_upload",
            "portrait_upload",
        ]
        labels = {
            "emergency_name": "Emergency contact name",
            "household_size": "Number of household members",
            "experience_years": "Years of experience",
        }
        widgets = {
            field: forms.Textarea(attrs={"rows": 2})
            for field in ("present_address", "permanent_address")
        }

    def __init__(self, *args, person, **kwargs):
        super().__init__(*args, **kwargs)
        self.person = person
        self.initial.update(
            first_name=person.first_name or person.username,
            last_name=person.last_name,
            specialty=person.specialty,
        )
        self.fields["emergency_name"].required = False
        if person.role != User.Role.RESIDENT:
            for field in (
                "present_address",
                "permanent_address",
                "household_size",
                "document_type",
            ):
                del self.fields[field]
        if person.role != User.Role.TECH:
            del self.fields["specialty"], self.fields["experience_years"]
        else:
            self.fields["document_upload"].label = "NID photo"
            self.fields["document_number"].label = "NID number"
        if person.role == User.Role.MANAGER:
            del self.fields["document_upload"], self.fields["document_number"]

    def sections(self):
        groups = [
            (
                "Personal details",
                (
                    "first_name",
                    "last_name",
                    "phone",
                    "emergency_name",
                    "emergency_phone",
                ),
            ),
            (
                "Home and household",
                ("present_address", "permanent_address", "household_size"),
            ),
            ("Work details", ("specialty", "experience_years")),
            (
                "Photos and identification",
                (
                    "portrait_upload",
                    "document_type",
                    "document_number",
                    "document_upload",
                ),
            ),
        ]
        for title, names in groups:
            fields = [self[name] for name in names if name in self.fields]
            if fields:
                yield title, fields

    def clean(self):
        data = super().clean()
        if data.get("household_size") == 0:
            self.add_error("household_size", "Enter at least one household member.")
        if self.person.role == User.Role.RESIDENT:
            kind = data.get("document_type")
            if not kind and (
                self.instance.document_photo
                or data.get("document_upload")
                or data.get("document_number")
            ):
                self.add_error("document_type", "Choose NID or birth certificate.")
            elif (
                self.instance.document_photo
                and kind != self.instance.document_type
                and not data.get("document_upload")
            ):
                self.add_error(
                    "document_upload", "Upload the new document when changing its type."
                )
        return data


class DocumentRequestForm(forms.Form):
    item = forms.ChoiceField(label="Missing item")
    note = forms.CharField(
        required=False,
        max_length=400,
        label="Instructions (optional)",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, person, profile, **kwargs):
        super().__init__(*args, **kwargs)
        pending = set(
            person.document_requests.filter(submitted_at__isnull=True).values_list(
                "item", flat=True
            )
        )
        self.fields["item"].choices = [
            (key, label)
            for key, label in DocumentRequest.Item.choices
            if not getattr(profile, key, None) and key not in pending
        ]


class AccountPasswordChangeForm(PasswordChangeForm):
    def clean_new_password1(self):
        password = self.cleaned_data["new_password1"]
        if self.user.must_change_password and self.user.check_password(password):
            raise forms.ValidationError(
                "Choose a password different from your temporary password."
            )
        return password

    def save(self, commit=True):
        self.user.must_change_password = False
        return super().save(commit=commit)


class NoticeTemplateForm(forms.ModelForm):
    class Meta:
        model = NoticeTemplate
        fields = ["title", "message"]
        widgets = {"message": CKEditor5Widget(config_name="listing")}

    def clean_message(self):
        message = clean_rich_text(self.cleaned_data["message"])
        if not unescape(strip_tags(message)).strip():
            raise forms.ValidationError("Enter a notice message.")
        return message


class AnnouncementForm(NoticeTemplateForm):
    starter_message = (
        "<p>সম্মানিত [প্রাপক],</p>"
        "<p>[কী ঘটবে, কেন এই নোটিশ দেওয়া হচ্ছে এবং কাদের জন্য এটি প্রযোজ্য তা লিখুন।]</p>"
        "<ul><li><strong>তারিখ ও সময়:</strong> [তারিখ ও সময়]</li>"
        "<li><strong>স্থান:</strong> [ভবন, ব্লক বা স্থান]</li></ul>"
        "<p><strong>করণীয়:</strong> [প্রাপককে কী করতে হবে এবং কত তারিখের মধ্যে তা জানিয়ে দিন।]</p>"
        "<p>আপনার সহযোগিতার জন্য ধন্যবাদ।</p>"
    )

    audience = forms.ChoiceField(
        label="প্রাপক",
        choices=[
            ("all", "সকল বাসিন্দা ও টেকনিশিয়ান"),
            ("resident", "সকল বাসিন্দা"),
            ("technician", "সকল টেকনিশিয়ান"),
            ("individual", "নির্দিষ্ট একজন"),
        ],
    )
    person = forms.ModelChoiceField(
        queryset=User.objects.none(), required=False, label="নির্দিষ্ট প্রাপকের নাম"
    )

    building = forms.ModelChoiceField(
        queryset=Building.objects.none(),
        required=False,
        label="ভবন",
        empty_label="সকল ভবন",
    )
    block = forms.ChoiceField(required=False, label="ব্লক (ঐচ্ছিক)")
    floor = forms.TypedChoiceField(
        required=False, coerce=int, empty_value=None, label="তলা (ঐচ্ছিক)"
    )
    publish_at = forms.DateTimeField(
        required=False,
        label="প্রকাশের সময় (খালি রাখলে এখনই)",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )
    expires_at = forms.DateTimeField(
        required=False,
        label="আর্কাইভে যাওয়ার সময় (ঐচ্ছিক)",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )

    class Media:
        js = ("building-locations.js",)

    class Meta(NoticeTemplateForm.Meta):
        model = Announcement
        fields = [
            "issuing_office",
            "audience",
            "person",
            "building",
            "block",
            "floor",
            "title",
            "message",
            "contact",
            "publish_at",
            "expires_at",
            "requires_ack",
        ]
        labels = {
            "issuing_office": "জারিকারী ভবন বা দপ্তর (ঐচ্ছিক)",
            "title": "বিষয় (নোটিশের শিরোনাম)",
            "message": "নোটিশের বক্তব্য",
            "contact": "যোগাযোগের নম্বর বা ইমেইল (ঐচ্ছিক)",
            "requires_ack": "প্রাপকের পড়ার স্বীকৃতি চাই",
        }

    def __init__(self, *args, recipients, buildings, partial=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not (kwargs.get("initial") or {}).get("publish_at"):
            self.initial["publish_at"] = None
        self.partial = partial
        self.fields["building"].queryset = buildings
        configure_locations(self, buildings, notice=True)
        self.fields["person"].queryset = recipients
        if partial:
            for field in self.fields.values():
                field.required = False
        if not self.is_bound and not self.instance.pk:
            self.initial.setdefault("message", self.starter_message)

    def sections(self):
        groups = [
            ("নোটিশের বিষয়বস্তু", ["issuing_office", "title", "message", "contact"]),
            ("প্রাপক নির্বাচন", ["audience", "person", "building", "block", "floor"]),
            ("প্রকাশ ও স্বীকৃতি", ["publish_at", "expires_at", "requires_ack"]),
        ]
        return [(label, [self[name] for name in names]) for label, names in groups]

    def clean_message(self):
        if self.partial and not self.cleaned_data["message"]:
            return ""
        return super().clean_message()

    def clean(self):
        data = super().clean()
        if self.partial:
            return data
        now = timezone.now()
        start = max(data.get("publish_at") or now, now)
        if data.get("expires_at") and data["expires_at"] <= start:
            self.add_error(
                "expires_at", "মেয়াদ শেষের সময় প্রকাশের সময় ও বর্তমান সময়ের পরে দিন।"
            )
        if (data.get("block") or data.get("floor") is not None) and not data.get(
            "building"
        ):
            self.add_error("building", "ব্লক বা তলা বাছতে আগে ভবন নির্বাচন করুন।")
        if (data.get("block") or data.get("floor") is not None) and (
            data.get("audience") == "technician"
            or (
                data.get("audience") == "individual"
                and data.get("person")
                and data["person"].role == User.Role.TECH
            )
        ):
            self.add_error(
                "building",
                "টেকনিশিয়ানের জন্য শুধু ভবন বাছুন। ব্লক ও তলা বাসিন্দাদের ইউনিট অনুযায়ী প্রযোজ্য।",
            )
        if (
            data.get("audience") == "individual"
            and not data.get("person")
            and "person" not in self.errors
        ):
            self.add_error("person", "Select a recipient.")
        return data
