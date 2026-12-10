from django.contrib import admin
from django.contrib.auth import views as auth
from django.urls import path, reverse_lazy
from django.views.generic.base import RedirectView, TemplateView
from portal import views as v
from portal.admin import seed_university_demo_view
from portal.forms import AccountPasswordChangeForm
from portal import incidents, messaging, notices, rentals

urlpatterns = [
    path(
        "admin/university-demo/seed/",
        admin.site.admin_view(seed_university_demo_view),
        name="admin_seed_university_demo",
    ),
    path("admin/", admin.site.urls),
    path(
        "login/", v.AccountLoginView.as_view(template_name="login.html"), name="login"
    ),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("activate/<uidb64>/<token>/", v.ActivateView.as_view(), name="activate"),
    path(
        "password/change/",
        auth.PasswordChangeView.as_view(
            form_class=AccountPasswordChangeForm,
            template_name="form.html",
            success_url=reverse_lazy("dashboard"),
        ),
        name="password_change",
    ),
    path("", rentals.board, name="rental_board"),
    path(
        "to-let/guide/",
        TemplateView.as_view(template_name="rentals/guide.html"),
        name="rental_guide",
    ),
    path("to-let/contact/", rentals.contacts, name="rental_contacts"),
    path("notices/post/", notices.compose, name="post_announcement"),
    path("notices/library/", notices.library, name="notice_library"),
    path("notices/drafts/<int:pk>/", notices.compose, name="notice_edit"),
    path("notices/drafts/<int:pk>/confirm/", notices.confirm, name="notice_confirm"),
    path("notices/<int:pk>/acknowledge/", notices.acknowledge, name="notice_ack"),
    path("notices/<int:pk>/receipts/", notices.receipts, name="notice_receipts"),
    path("dashboard/", v.dashboard, name="dashboard"),
    path(
        "to-let/", RedirectView.as_view(pattern_name="rental_board", query_string=True)
    ),
    path("to-let/manage/", rentals.manage, name="rental_manage"),
    path("to-let/new/", rentals.editor, name="rental_new"),
    path("to-let/<int:pk>/", rentals.detail, name="rental_detail"),
    path("to-let/<int:pk>/edit/", rentals.editor, name="rental_edit"),
    path("to-let/editor/uploads/", rentals.inline_upload, name="rental_inline_upload"),
    path("to-let/<int:pk>/preview/", rentals.preview, name="rental_preview"),
    path("to-let/<int:pk>/viewings/", rentals.viewings, name="rental_viewings"),
    path(
        "to-let/<int:pk>/gallery/<int:photo_id>/",
        rentals.media,
        {"kind": "gallery"},
        name="rental_gallery",
    ),
    path(
        "to-let/<int:pk>/preview/gallery/<int:photo_id>/",
        rentals.media,
        {"kind": "gallery", "draft_preview": True},
        name="preview_gallery",
    ),
    path(
        "to-let/<int:pk>/preview/media/<slug:kind>/",
        rentals.media,
        {"draft_preview": True},
        name="preview_media",
    ),
    path("to-let/<int:pk>/withdraw/", rentals.withdraw, name="rental_withdraw"),
    path("to-let/<int:pk>/media/<slug:kind>/", rentals.media, name="rental_media"),
    path("incidents/", incidents.board, name="incident_board"),
    path("incidents/<int:pk>/", incidents.detail, name="incident_detail"),
    path("tickets/<int:pk>/group/", incidents.create, name="incident_create"),
    path("tickets/", v.tickets, name="tickets"),
    path("tickets/new/", v.new_ticket, name="new_ticket"),
    path("tickets/<int:pk>/", v.detail, name="detail"),
    path("tickets/<int:pk>/edit/", v.edit_ticket, name="edit_ticket"),
    path("tickets/<int:pk>/<slug:action>/", v.ticket_action, name="action"),
    path("photos/<int:pk>/", v.photo, name="photo"),
    path("units/", v.units, name="units"),
    path("units/new/", v.unit_form, name="unit_new"),
    path("units/<int:pk>/edit/", v.unit_form, name="unit_edit"),
    path("units/<int:pk>/assign/", v.assign_unit, name="unit_assign"),
    path("occupancy/<int:pk>/close/", v.move_out, name="move_out"),
    path("profile/", v.my_profile, name="my_profile"),
    path("profile/edit/", v.edit_my_profile, name="edit_my_profile"),
    path("profile/images/<slug:kind>/", v.my_profile_image, name="my_profile_image"),
    path(
        "people/<int:pk>/documents/request/",
        v.request_document,
        name="request_document",
    ),
    path("people/", v.people, name="people"),
    path(
        "people/residents/new/", v.add_person, {"role": "resident"}, name="add_resident"
    ),
    path(
        "people/technicians/new/",
        v.add_person,
        {"role": "technician"},
        name="add_technician",
    ),
    path("people/<int:pk>/profile/", v.person_profile, name="person_profile"),
    path(
        "people/<int:pk>/profile/images/<slug:kind>/",
        v.profile_image,
        name="profile_image",
    ),
    path("people/invite/", v.invite, name="invite"),
    path("people/<int:pk>/<slug:action>/", v.person_action, name="person_action"),
    path("notifications/", v.notifications, name="notifications"),
    path("messages/", messaging.inbox, name="inbox"),
    path("messages/new/", messaging.compose, name="compose_message"),
    path("messages/<int:person_id>/", messaging.conversation, name="conversation"),
    path("notifications/<int:pk>/read/", v.read_notice, name="read_notice"),
    path("reports/", v.reports, name="reports"),
]
