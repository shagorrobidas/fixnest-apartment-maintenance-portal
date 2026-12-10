from html import unescape
from io import StringIO
from itertools import zip_longest

from django import forms
from django.conf import settings
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import CommandError, call_command
from django.http import Http404
from django.template.response import TemplateResponse
from django.utils.html import strip_tags
from django.views.decorators.http import require_POST
from .site_text import load_text
from .text_directory import directory, page_name
from unfold.admin import ModelAdmin
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from .forms import NoticeTemplateForm, PhoneField, UnitForm
from .models import (
    Building,
    BuildingLocation,
    Category,
    ContactEnquiry,
    NoticeTemplate,
    RentalListing,
    SiteText,
    Unit,
    User,
)
from .rentals import FAQForm, FAQSet
from .templatetags.rental_text import clean_rich_text


@require_POST
def seed_university_demo_view(request):
    if not settings.DEBUG:
        raise Http404
    if not request.user.is_superuser:
        raise PermissionDenied

    output = StringIO()
    error = None
    try:
        call_command(
            getattr(settings, "UNIVERSITY_DEMO_SEED_COMMAND", "seed_university_demo"),
            stdout=output,
        )
    except CommandError as exc:
        error = str(exc)

    request.current_app = admin.site.name
    return TemplateResponse(
        request,
        "admin/university_demo_result.html",
        {
            **admin.site.each_context(request),
            "title": "University demo data",
            "seed_output": output.getvalue(),
            "seed_error": error,
        },
        status=400 if error else 200,
    )


@admin.register(User)
class FixNestUserAdmin(UserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm
    fieldsets = UserAdmin.fieldsets + (
        ("FixNest", {"fields": ("role", "specialty", "buildings")}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("FixNest", {"fields": ("email", "role", "buildings")}),
    )
    list_display = ("username", "email", "role", "is_active", "is_staff")
    list_filter = ("role", "is_active", "is_staff", "buildings")
    search_fields = ("username", "email", "first_name", "last_name")


admin.site.unregister(Group)


@admin.register(Group)
class FixNestGroupAdmin(GroupAdmin, ModelAdmin):
    pass


@admin.register(NoticeTemplate)
class NoticeTemplateAdmin(ModelAdmin):
    form = NoticeTemplateForm
    search_fields = ("title", "message")


@admin.register(Building)
class BuildingAdmin(ModelAdmin):
    search_fields = ("name",)


@admin.register(BuildingLocation)
class BuildingLocationAdmin(ModelAdmin):
    list_display = ("building", "block", "floor")
    list_filter = ("building",)
    search_fields = ("building__name", "block")

    def get_readonly_fields(self, request, obj=None):
        return ("building",) if obj and obj.units.exists() else ()


@admin.register(Category)
class CategoryAdmin(ModelAdmin):
    list_display = ("name", "active")
    list_filter = ("active",)
    search_fields = ("name",)


@admin.register(Unit)
class UnitAdmin(ModelAdmin):
    form = UnitForm
    list_display = ("number", "building", "block", "floor", "active")
    list_filter = ("building", "active")
    list_select_related = ("building",)
    search_fields = ("number", "building__name")


@admin.register(ContactEnquiry)
class ContactEnquiryAdmin(ModelAdmin):
    list_display = ("name", "email", "created_at")
    readonly_fields = ("name", "email", "message", "created_at")
    search_fields = ("name", "email", "message")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False


class SuperuserContentAdmin(ModelAdmin):
    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class PageFilter(admin.SimpleListFilter):
    title = "Page"
    parameter_name = "page_area"

    def lookups(self, request, model_admin):
        labels = load_text(request)[0]["text_editor"]
        sections = (
            model_admin.get_queryset(request)
            .order_by("section")
            .values_list("section", flat=True)
            .distinct()
        )
        return [(s, page_name(s, labels)) for s in sections]

    def queryset(self, request, queryset):
        return queryset.filter(section=self.value()) if self.value() else queryset


class ModifiedTextFilter(admin.SimpleListFilter):
    title = "Published changes"
    parameter_name = "modified"

    def lookups(self, request, model_admin):
        return [("1", "Changed")]

    def queryset(self, request, queryset):
        return queryset.exclude(replacement="") if self.value() == "1" else queryset


@admin.register(SiteText)
class SiteTextAdmin(SuperuserContentAdmin):
    change_list_template = "admin/portal/sitetext/directory.html"
    change_form_template = "admin/portal/sitetext/editor.html"
    list_filter = (PageFilter, ModifiedTextFilter)
    list_per_page = 30
    search_fields = ("original", "replacement", "section", "key")
    fields = ("replacement",)

    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(request, extra_context)
        if not hasattr(response, "context_data"):
            return response
        context = response.context_data
        labels = load_text(request)[0]["text_editor"]
        cl = context["cl"]
        section = request.GET.get("page_area", "")
        modified = request.GET.get("modified") == "1"
        browsing = not (section or cl.query or modified)
        context.update(
            browsing=browsing,
            selected_section=section,
            modified=modified,
            page_title=page_name(section, labels) if section else "",
        )
        if browsing:
            context["groups"] = directory(self.get_queryset(request), labels)
        else:
            context["entries"] = [
                (obj, page_name(obj.section, labels)) for obj in cl.result_list
            ]
        return response

    def render_change_form(
        self, request, context, add=False, change=False, form_url="", obj=None
    ):
        if obj:
            context["page_title"] = page_name(
                obj.section, load_text(request)[0]["text_editor"]
            )
        return super().render_change_form(request, context, add, change, form_url, obj)


class ListingFAQsWidget(forms.Widget):
    template_name = "portal/widgets/listing_faqs.html"

    class Media:
        js = ("admin-listing-faqs.js",)

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"].update(value=value or [], limit=FAQSet.max_num)
        return context

    def value_from_datadict(self, data, files, name):
        questions = data.getlist(f"{name}_question")
        answers = data.getlist(f"{name}_answer")
        return [
            {"question": q, "answer": a}
            for q, a in zip_longest(questions, answers, fillvalue="")
            if q.strip() or a.strip()
        ]

    def value_omitted_from_data(self, data, files, name):
        return False


class ListingCopyForm(forms.ModelForm):
    revision = forms.IntegerField(widget=forms.HiddenInput)
    contact_phone = PhoneField(required=False)
    faqs = forms.Field(
        required=False, widget=ListingFAQsWidget, label="Frequently asked questions"
    )

    class Meta:
        model = RentalListing
        fields = (
            "title",
            "address",
            "description",
            "amenities",
            "conditions",
            "faqs",
            "contact_name",
            "contact_phone",
            "viewing_hours",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["revision"] = self.instance.version
        for field in self.Meta.fields:
            self.fields[field].required = self.instance.published and field not in (
                "amenities",
                "faqs",
                "viewing_hours",
            )

    def clean_faqs(self):
        rows = self.cleaned_data.get("faqs") or []
        if not isinstance(rows, list) or len(rows) > FAQSet.max_num:
            raise ValidationError("Enter a list of up to twenty questions and answers.")
        result = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValidationError("Each entry needs a question and an answer.")
            form = FAQForm(row)
            if self.instance.draft:
                for field in form.fields.values():
                    field.required = False
            if not form.is_valid():
                raise ValidationError("Check the question and answer in each entry.")
            result.append(form.cleaned_data)
        return result

    def clean(self):
        data = super().clean()
        if self.instance.version != data.get("revision"):
            raise ValidationError(
                "This listing has changed. Reload the page before saving."
            )
        for key in ("conditions", "description"):
            if key in data:
                data[key] = clean_rich_text(data[key])
                if (
                    self.instance.published
                    and not unescape(strip_tags(data[key])).strip()
                ):
                    self.add_error(key, "Enter text before publishing.")
        return data


@admin.register(RentalListing)
class RentalListingAdmin(SuperuserContentAdmin):
    form = ListingCopyForm
    fields = (*ListingCopyForm.Meta.fields, "revision")
    list_display = ("title", "unit", "published", "draft")
    list_filter = ("published", "draft", "unit__building")
    list_select_related = ("unit__building",)
    search_fields = ("title", "unit__number", "unit__building__name", "contact_name")

    def get_queryset(self, request):
        listings = super().get_queryset(request)
        # Django wraps change POSTs in a transaction. Check the revision under the same lock as the save.
        if (
            request.method == "POST"
            and request.resolver_match.url_name == "portal_rentallisting_change"
        ):
            return listings.select_for_update()
        return listings

    def save_model(self, request, obj, form, change):
        obj.version += 1
        obj.save(update_fields=[*ListingCopyForm.Meta.fields, "version"])
