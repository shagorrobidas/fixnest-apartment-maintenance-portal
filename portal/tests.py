import tempfile
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from .models import *


class PortalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        a = Building.objects.create(name="Cedar Court")
        b = Building.objects.create(name="Other Block")
        cls.u = Unit.objects.create(building=a, number="302", floor=3)
        cls.v = Unit.objects.create(building=a, number="303", floor=3)
        cls.other = Unit.objects.create(building=b, number="601", floor=6)
        cls.cat = Category.objects.create(name="Plumbing")
        for k, role, building in [
            ("manager", "manager", a),
            ("resident", "resident", a),
            ("neighbor", "resident", a),
            ("tech", "technician", a),
            ("tech2", "technician", a),
            ("outsider", "technician", b),
        ]:
            user = get_user_model().objects.create_user(
                k, email=k + "@example.test", password="Temp_testing_493!x", role=role
            )
            user.buildings.add(building)
            setattr(cls, k, user)
        cls.occ = Occupancy.objects.create(
            unit=cls.u, resident=cls.resident, starts=timezone.localdate()
        )

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patch = override_settings(
            MEDIA_ROOT=temp.name,
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        )
        patch.enable()
        self.addCleanup(patch.disable)

    def login(self, u):
        self.client.force_login(u)

    def img(self):
        f = BytesIO()
        Image.new("RGB", (32, 24), "teal").save(f, "PNG")
        return SimpleUploadedFile("image.png", f.getvalue(), content_type="image/png")

    def ticket(self):
        self.login(self.resident)
        result = self.client.post(
            reverse("new_ticket"),
            {
                "title": "Pipe leak",
                "description": "Water under sink",
                "category": self.cat.pk,
                "photo": self.img(),
            },
        )
        self.assertEqual(result.status_code, 302)
        return Ticket.objects.get(title="Pipe leak")

    def action(self, t, a, **data):
        return self.client.post(reverse("action", args=[t.pk, a]), data)

    def assign(self, t, tech=None):
        self.login(self.manager)
        self.assertEqual(
            self.action(
                t, "assign", priority="high", assignee=(tech or self.tech).pk
            ).status_code,
            302,
        )

    def test_report_issue_editor(self):
        self.login(self.resident)
        url = reverse("new_ticket")
        self.assertContains(self.client.get(url), "django_ckeditor_5/dist/bundle.js")
        data = {
            "title": "Leak",
            "category": self.cat.pk,
            "description": "<p>&nbsp;</p>",
        }
        self.assertIn("description", self.client.post(url, data).context["form"].errors)
        data["description"] = "<p><strong>Water</strong> under sink</p>"
        self.assertEqual(self.client.post(url, data).status_code, 302)
        ticket = Ticket.objects.get(title="Leak")
        self.assertEqual(ticket.description, "Water under sink")
        self.assertContains(
            self.client.get(reverse("detail", args=[ticket.pk])), data["description"]
        )
        data["description"] = "<ul><li>Valve replaced</li></ul>"
        self.assertEqual(
            self.client.post(
                reverse("edit_ticket", args=[ticket.pk]), data
            ).status_code,
            302,
        )
        self.assertContains(
            self.client.get(reverse("detail", args=[ticket.pk])), data["description"]
        )
        Ticket.objects.filter(pk=ticket.pk).update(
            description="Literal <tag>\nSecond line", description_html=""
        )
        self.assertContains(
            self.client.get(reverse("detail", args=[ticket.pk])),
            "Literal &lt;tag&gt;<br>Second line",
        )

    def test_real_login_and_logout(self):
        self.assertRedirects(self.client.get("/dashboard/"), "/login/?next=/dashboard/")
        self.assertEqual(
            self.client.post(
                "/login/", {"username": "resident", "password": "wrong"}
            ).status_code,
            200,
        )
        self.assertRedirects(
            self.client.post(
                "/login/", {"username": "resident", "password": "Temp_testing_493!x"}
            ),
            reverse("dashboard"),
        )
        self.assertEqual(self.client.get("/logout/").status_code, 405)
        self.assertRedirects(self.client.post("/logout/"), "/login/")

    def test_full_workflow_reopen_and_close(self):
        t = self.ticket()
        self.assign(t)
        self.login(self.tech)
        self.assertEqual(self.action(t, "resolve", note="Too early").status_code, 403)
        self.assertEqual(self.action(t, "start").status_code, 302)
        self.assertContains(self.action(t, "resolve"), "This field is required")
        self.assertEqual(
            self.action(
                t, "resolve", note="Replaced valve", photo=self.img()
            ).status_code,
            302,
        )
        self.login(self.resident)
        self.assertContains(
            self.client.get(reverse("detail", args=[t.pk])), "Replaced valve"
        )
        self.assertEqual(self.action(t, "reopen", note="Still drips").status_code, 302)
        t.refresh_from_db()
        self.assertEqual(t.status, Ticket.Status.REOPENED)
        self.assertIsNone(t.assignee_id)
        self.assign(t)
        self.login(self.tech)
        self.assertEqual(self.action(t, "start").status_code, 302)
        self.assertEqual(self.action(t, "resolve", note="New gasket").status_code, 302)
        self.assertEqual(self.action(t, "close").status_code, 403)
        self.login(self.resident)
        self.assertEqual(self.action(t, "close").status_code, 302)
        t.refresh_from_db()
        self.assertEqual(t.status, Ticket.Status.CLOSED)
        self.assertGreaterEqual(t.events.count(), 8)

    def test_private_attachment_and_internal_notes(self):
        t = self.ticket()
        p = t.photos.get()
        url = reverse("photo", args=[p.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertTrue(b"".join(response.streaming_content).startswith(b"\xff\xd8"))
        self.login(self.neighbor)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("detail", args=[t.pk])).status_code, 404
        )
        self.login(self.manager)
        self.assertEqual(
            self.action(t, "internal", note="Private staffing note").status_code, 302
        )
        self.login(self.resident)
        self.assertNotContains(
            self.client.get(reverse("detail", args=[t.pk])), "Private staffing note"
        )

    def test_reassigned_tech_loses_access(self):
        t = self.ticket()
        self.assign(t)
        self.assign(t, self.tech2)
        self.login(self.tech)
        self.assertEqual(self.action(t, "start").status_code, 404)
        self.assertEqual(
            self.client.get(reverse("photo", args=[t.photos.get().pk])).status_code, 404
        )

    def test_manager_assignment_is_scoped(self):
        t = self.ticket()
        self.login(self.manager)
        response = self.action(t, "assign", assignee=self.outsider.pk, priority="high")
        self.assertContains(response, "Select a valid choice")
        self.assertIsNone(Ticket.objects.get(pk=t.pk).assignee_id)
        self.assertEqual(
            self.client.get(reverse("unit_edit", args=[self.other.pk])).status_code, 404
        )

    def test_unit_occupancy_keeps_original_ticket(self):
        t = self.ticket()
        self.login(self.manager)
        response = self.client.get("/units/?kind=occupied")
        self.assertContains(response, "302")
        self.assertNotContains(response, "303")
        self.assertEqual(
            self.client.post(
                reverse("unit_assign", args=[self.v.pk]), {"resident": self.resident.pk}
            ).status_code,
            302,
        )
        self.assertContains(self.client.get("/units/?kind=vacant"), "302")
        t.refresh_from_db()
        self.assertEqual(t.unit_id, self.u.pk)
        occ = Occupancy.objects.get(resident=self.resident, ends=None)
        self.assertEqual(
            self.client.post(reverse("move_out", args=[occ.pk])).status_code, 302
        )
        self.assertFalse(
            Occupancy.objects.filter(resident=self.resident, ends=None).exists()
        )

    def test_invite_requires_password_change(self):
        self.login(self.manager)
        result = self.client.post(
            reverse("invite"),
            {
                "name": "New Resident",
                "email": "new@example.test",
                "role": "resident",
                "building": self.u.building_id,
            },
        )
        self.assertEqual(result.status_code, 302)
        person = User.objects.get(email="new@example.test")
        email = mail.outbox[0]
        html, mime = email.alternatives[0]
        self.assertEqual(mime, "text/html")
        self.assertIn("Cedar Court", html)
        self.assertIn('href="http://testserver/login/"', html)
        self.assertIn(person.username, html)
        body = email.body.splitlines()
        self.assertIn("UID: " + person.username, body)
        password = next(
            line.removeprefix("Temporary password: ")
            for line in body
            if line.startswith("Temporary password: ")
        )
        self.client.logout()
        change = reverse("password_change")
        self.assertRedirects(
            self.client.post(
                reverse("login"), {"username": person.username, "password": password}
            ),
            change,
        )
        self.assertRedirects(self.client.get(reverse("tickets")), change)
        self.assertContains(
            self.client.post(
                change,
                {
                    "old_password": password,
                    "new_password1": password,
                    "new_password2": password,
                },
            ),
            "different from your temporary",
        )
        new = "Sufficiently_unique_190!"
        self.assertRedirects(
            self.client.post(
                change,
                {"old_password": password, "new_password1": new, "new_password2": new},
            ),
            reverse("dashboard"),
        )
        person.refresh_from_db()
        self.assertFalse(person.must_change_password)
        self.assertFalse(person.check_password(password))
        self.assertTrue(person.check_password(new))

    def test_credential_email_retry(self):
        self.login(self.manager)
        with patch("portal.views.send_mail", side_effect=OSError):
            self.client.post(
                reverse("invite"),
                {
                    "name": "New Tech",
                    "email": "new@example.test",
                    "role": "technician",
                    "building": self.u.building_id,
                },
            )
        person = User.objects.get(email="new@example.test")
        self.assertFalse(person.has_usable_password())
        resend = reverse("person_action", args=[person.pk, "resend"])
        self.assertRedirects(self.client.post(resend), reverse("people"))
        first = mail.outbox[-1].body.split("Temporary password: ")[1]
        with patch("portal.views.send_mail", side_effect=OSError):
            self.client.post(resend)
        person.refresh_from_db()
        self.assertTrue(person.check_password(first))
        self.client.post(resend)
        person.refresh_from_db()
        self.assertFalse(person.check_password(first))
        self.assertTrue(
            person.check_password(mail.outbox[-1].body.split("Temporary password: ")[1])
        )

    def test_notice_editor_templates_and_formatting(self):
        self.login(self.manager)
        url = reverse("post_announcement")
        page = self.client.get(url)
        self.assertContains(page, "django_ckeditor_5/dist/bundle.js")
        self.assertContains(page, "notice-templates.js")
        self.assertEqual(page.context["form"]["issuing_office"].value(), "Cedar Court")
        self.manager.buildings.add(self.other.building)
        self.assertFalse(self.client.get(url).context["form"]["issuing_office"].value())
        self.assertIn("করণীয়:", page.context["form"]["message"].value())
        edited = "<p>আগামীকাল সকাল দশটায় সভা হবে।</p>"
        invalid = self.client.post(
            url, {"title": "", "message": edited, "audience": "all"}
        )
        self.assertEqual(invalid.context["form"]["message"].value(), edited)
        drafts = page.context["notice_templates"]
        for draft in drafts:
            self.assertContains(page, draft["title"])
        data = {
            "title": drafts[-1]["title"],
            "message": "<p>&nbsp;</p>",
            "audience": "resident",
            "issuing_office": "মেঘনা ভবন",
            "contact": "office@example.test",
        }
        self.assertContains(self.client.post(url, data), "Enter a notice message.")
        data["message"] = (
            drafts[-1]["message"].replace("[স্থান]", "কমিউনিটি হল")
            + "<script>unexpected()</script>"
        )
        self.assertRedirects(self.client.post(url, data), reverse("dashboard"))
        self.login(self.resident)
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "<strong>স্থান:</strong> কমিউনিটি হল")
        self.assertNotContains(page, "unexpected()")
        notice = Announcement.objects.get()
        self.assertContains(page, f"{notice.pk:04d}")
        for value in (
            "মেঘনা ভবন",
            "সকল বাসিন্দা",
            "office@example.test",
            "প্রকাশের তারিখ",
            "জারিকারী",
        ):
            self.assertContains(page, value)
        self.assertEqual(notice.signed_by, str(self.manager))

    def test_admin_can_create_and_edit_reusable_notice(self):
        admin = User.objects.create_superuser(
            "notice-admin", "notice@example.test", "testpassword"
        )
        self.login(admin)
        add_url = reverse("admin:portal_noticetemplate_add")
        self.assertContains(
            self.client.get(add_url), "django_ckeditor_5/dist/bundle.js"
        )
        title = "পরিচ্ছন্নতা কার্যক্রম"
        self.assertEqual(
            self.client.post(
                add_url, {"title": title, "message": "<p>প্রথম দিন</p>"}
            ).status_code,
            302,
        )
        template = NoticeTemplate.objects.get(title=title)
        edit_url = reverse("admin:portal_noticetemplate_change", args=[template.pk])
        message = "<p><strong>শুক্রবার</strong> সকাল দশটা</p>"
        self.assertEqual(
            self.client.post(
                edit_url, {"title": title, "message": message}
            ).status_code,
            302,
        )
        self.login(self.manager)
        page = self.client.get(reverse("post_announcement"))
        self.assertIn(
            {"title": title, "message": message}, page.context["notice_templates"]
        )
        self.assertNotContains(page, 'id="apply-notice-template"')
        self.assertFalse(Announcement.objects.exists())

    def test_private_draft_preview_schedule_acknowledgement_and_archive(self):
        self.login(self.manager)
        compose = reverse("post_announcement")
        library = reverse("notice_library")
        self.assertRedirects(
            self.client.post(compose, {"intent": "draft", "title": "Lift service"}),
            library,
        )
        draft = NoticeDraft.objects.get(author=self.manager)
        edit = reverse("notice_edit", args=[draft.pk])
        self.assertEqual(
            self.client.get(edit).context["form"]["title"].value(), "Lift service"
        )
        second_manager = User.objects.create_user(
            "second-manager", email="second@example.test", role="manager"
        )
        second_manager.buildings.add(self.u.building)
        self.login(second_manager)
        self.assertEqual(self.client.get(edit).status_code, 404)
        self.assertNotContains(self.client.get(library), "Lift service")

        self.login(self.manager)
        self.u.block = "East"
        self.u.save()
        start = (timezone.localtime() + timedelta(days=1)).replace(
            second=0, microsecond=0
        )
        end = start + timedelta(hours=3)
        payload = {
            "intent": "preview",
            "revision": draft.revision,
            "title": "Lift service",
            "message": "<p>Use the second lift.</p>",
            "audience": "all",
            "building": self.u.building_id,
            "block": "East",
            "floor": self.u.floor,
            "requires_ack": "on",
            "publish_at": start.strftime("%Y-%m-%dT%H:%M"),
            "expires_at": end.strftime("%Y-%m-%dT%H:%M"),
        }
        preview = self.client.post(edit, payload)
        self.assertContains(preview, self.resident.email)
        self.assertEqual(preview.context["people"], [self.resident])
        self.assertFalse(Announcement.objects.exists())
        confirm = reverse("notice_confirm", args=[draft.pk])
        token = {"preview_token": preview.context["preview_token"]}
        self.assertRedirects(self.client.post(confirm, token), reverse("dashboard"))
        self.assertEqual(self.client.post(confirm, token).status_code, 404)
        self.assertFalse(NoticeDraft.objects.exists())
        self.assertContains(self.client.get(library), "Lift service")
        notice = Announcement.objects.get()
        ack = reverse("notice_ack", args=[notice.pk])
        receipts = reverse("notice_receipts", args=[notice.pk])
        self.login(self.resident)
        self.assertNotContains(self.client.get(reverse("dashboard")), "Lift service")
        self.assertEqual(self.client.post(ack).status_code, 404)
        with patch("django.utils.timezone.now", return_value=start):
            self.assertContains(self.client.get(reverse("dashboard")), "Lift service")
            self.client.post(ack)
            self.assertRedirects(self.client.post(ack), reverse("dashboard"))
            self.assertEqual(notice.acknowledged_by.count(), 1)
            self.assertEqual(self.client.get(receipts).status_code, 403)
            self.login(self.neighbor)
            self.assertEqual(self.client.post(ack).status_code, 404)
            self.login(second_manager)
            self.assertEqual(self.client.get(receipts).status_code, 404)
            self.login(self.manager)
            self.assertContains(self.client.get(receipts), "স্বীকৃতি দিয়েছেন")
        with patch("django.utils.timezone.now", return_value=end):
            self.login(self.resident)
            self.assertNotContains(
                self.client.get(reverse("dashboard")), "Lift service"
            )
            self.assertContains(self.client.get(library), "Lift service")
            self.assertEqual(self.client.post(ack).status_code, 404)
            self.login(self.neighbor)
            self.assertNotContains(self.client.get(library), "Lift service")

    def test_preview_rechecks_audience_and_draft_revision(self):
        self.login(self.manager)
        payload = {
            "intent": "preview",
            "audience": "resident",
            "title": "Reminder",
            "message": "Please reply.",
        }
        preview = self.client.post(reverse("post_announcement"), payload)
        draft = preview.context["draft"]
        edit = reverse("notice_edit", args=[draft.pk])
        confirm = reverse("notice_confirm", args=[draft.pk])
        token = {"preview_token": preview.context["preview_token"]}
        self.neighbor.buildings.clear()
        self.assertRedirects(self.client.post(confirm, token), edit)
        self.assertFalse(Announcement.objects.exists())
        self.client.post(
            edit,
            dict(payload, intent="draft", title="Revised", revision=draft.revision),
        )
        self.assertRedirects(
            self.client.post(
                edit, dict(payload, intent="draft", revision=draft.revision)
            ),
            edit,
        )
        draft.refresh_from_db()
        self.assertEqual(draft.data["title"], "Revised")
        self.assertRedirects(self.client.post(confirm, token), edit)
        invalid = self.client.post(
            edit,
            dict(payload, building=self.other.building_id, revision=draft.revision),
        )
        self.assertIn("building", invalid.context["form"].errors)
        expired = self.client.post(
            edit, dict(payload, expires_at="2020-01-01T12:00", revision=draft.revision)
        )
        self.assertIn("expires_at", expired.context["form"].errors)

    def test_admin_location_directory_and_dependent_selects(self):
        admin = User.objects.create_superuser(
            "location-admin", "locations@example.test", "testpassword"
        )
        self.login(admin)
        add = reverse("admin:portal_buildinglocation_add")
        self.assertEqual(
            self.client.post(
                add, {"building": self.u.building_id, "block": "West", "floor": 0}
            ).status_code,
            302,
        )
        location = BuildingLocation.objects.get(
            building_id=self.u.building_id, block="West", floor=0
        )
        self.login(self.manager)
        compose = reverse("post_announcement")
        page = self.client.get(compose)
        self.assertContains(page, '<select name="block"')
        self.assertContains(page, '<select name="floor"')
        self.assertContains(page, "building-locations.js")
        payload = {
            "building": self.u.building_id,
            "block": "West",
            "floor": "0",
            "intent": "draft",
            "title": "Ground floor",
        }
        self.assertRedirects(
            self.client.post(compose, payload), reverse("notice_library")
        )
        edit = reverse("notice_edit", args=[NoticeDraft.objects.get().pk])
        fields = self.client.get(edit).context["form"]
        self.assertEqual(fields["floor"].value(), "0")
        self.assertEqual(list(fields.fields["floor"].choices), [("", "সকল তলা"), (0, 0)])
        for changes, key in [
            ({"block": "Unknown"}, "block"),
            ({"floor": 3}, "floor"),
            ({"building": self.other.building_id}, "building"),
        ]:
            self.assertIn(
                key,
                self.client.post(compose, dict(payload, **changes))
                .context["form"]
                .errors,
            )
        add_unit = reverse("unit_new")
        self.assertRedirects(
            self.client.post(add_unit, dict(payload, number="W-001", active="on")),
            reverse("units"),
        )
        unit = Unit.objects.get(number="W-001")
        self.assertEqual(unit.location, location)
        self.login(admin)
        change = reverse("admin:portal_buildinglocation_change", args=[location.pk])
        self.assertEqual(
            self.client.post(change, {"block": "West Wing", "floor": 0}).status_code,
            302,
        )
        unit.refresh_from_db()
        self.assertEqual(unit.block, "West Wing")
        self.assertEqual(unit.floor, 0)
        self.assertContains(
            self.client.get(reverse("admin:portal_unit_change", args=[unit.pk])),
            "West Wing",
        )

    def test_older_unread_notifications_can_be_opened(self):
        ticket = self.ticket()
        oldest = Notification.objects.create(
            recipient=self.resident, ticket=ticket, text="Earlier update"
        )
        Notification.objects.bulk_create(
            [
                Notification(recipient=self.resident, ticket=ticket, text="Update")
                for _ in range(50)
            ]
        )
        self.login(self.resident)
        url = reverse("notifications")
        self.assertNotContains(self.client.get(url), oldest.text)
        self.assertContains(self.client.get(url, {"page": 2}), oldest.text)
        self.client.post(reverse("read_notice", args=[oldest.pk]))
        oldest.refresh_from_db()
        self.assertTrue(oldest.read)

    def test_notice_dashboard_audiences(self):
        url = reverse("post_announcement")
        for audience, recipients in [
            ("all", [self.resident, self.neighbor, self.tech, self.tech2]),
            ("resident", [self.resident, self.neighbor]),
            ("technician", [self.tech, self.tech2]),
            ("individual", [self.tech]),
        ]:
            self.login(self.manager)
            title = "Building update for " + audience
            data = {
                "audience": audience,
                "title": title,
                "message": "Water supply update.",
            }
            if audience == "individual":
                data["person"] = self.tech.pk
            self.assertRedirects(self.client.post(url, data), reverse("dashboard"))
            for person in (
                self.resident,
                self.neighbor,
                self.tech,
                self.tech2,
                self.outsider,
            ):
                self.login(person)
                page = self.client.get(reverse("dashboard"))
                if person in recipients:
                    self.assertContains(page, title)
                else:
                    self.assertNotContains(page, title)
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.login(self.manager)
        data["person"] = self.outsider.pk
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertEqual(Announcement.objects.count(), 4)

    def test_upload_validation_and_filters(self):
        self.login(self.resident)
        bad = SimpleUploadedFile("bad.jpg", b"not an image", content_type="image/jpeg")
        self.assertContains(
            self.client.post(
                "/tickets/new/",
                {
                    "title": "Bad",
                    "description": "Bad upload",
                    "category": self.cat.pk,
                    "photo": bad,
                },
            ),
            "could not be read",
        )
        t = self.ticket()
        self.assertContains(
            self.client.get("/tickets/", {"q": t.reference}), "Pipe leak"
        )
        self.assertNotContains(
            self.client.get("/tickets/", {"status": "closed"}), "Pipe leak"
        )

    def test_all_role_overviews_render(self):
        self.ticket()
        for person, phrase in [
            (self.resident, "A better-kept home"),
            (self.tech, "Your jobs, organized"),
            (self.manager, "Unit occupancy"),
        ]:
            self.login(person)
            self.assertContains(self.client.get(reverse("dashboard")), phrase)
        reports_response = self.client.get("/reports/")
        self.assertContains(reports_response, "Maintenance reports")
        self.assertContains(reports_response, "data-print-report")
        self.assertContains(self.client.get("/people/"), "resident")

    def test_notifications_and_info_request(self):
        t = self.ticket()
        self.login(self.manager)
        self.assertEqual(self.action(t, "ask", note="Where exactly?").status_code, 302)
        self.login(self.resident)
        self.assertContains(
            self.client.get("/notifications/"), "Request more information"
        )
        self.assertEqual(
            self.action(t, "reply", note="Under the sink.").status_code, 302
        )
        t.refresh_from_db()
        self.assertFalse(t.needs_info)

    def test_disable_does_not_change_occupancy(self):
        self.login(self.manager)
        self.assertEqual(
            self.client.post(
                reverse("person_action", args=[self.resident.pk, "disable"])
            ).status_code,
            302,
        )
        self.assertContains(self.client.get("/units/?kind=occupied"), "302")
        self.assertFalse(User.objects.get(pk=self.resident.pk).is_active)
