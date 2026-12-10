import tempfile
from datetime import timedelta
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .models import Building, ContactEnquiry, Occupancy, RentalListing, Unit, User
from .services import change_occupancy


class RentalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Building.objects.create(name="Cedar")
        cls.b = Building.objects.create(name="Maple")
        cls.unit = Unit.objects.create(building=cls.a, number="A1")
        cls.occupied = Unit.objects.create(building=cls.a, number="A2")
        cls.remote = Unit.objects.create(building=cls.b, number="B1")
        cls.archived = Unit.objects.create(building=cls.a, number="A3", active=False)
        for name, role, building in [
            ("manager", "manager", cls.a),
            ("neighbor", "manager", cls.b),
            ("resident", "resident", cls.a),
            ("tech", "technician", cls.b),
        ]:
            person = User.objects.create_user(
                name, email=name + "@example.test", role=role
            )
            person.buildings.add(building)
            setattr(cls, name, person)
        Occupancy.objects.create(
            resident=cls.resident, unit=cls.occupied, starts=timezone.localdate()
        )

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=folder))
        self.client.force_login(self.manager)
        self.data = dict(
            unit=self.unit.pk,
            title="Bright corner apartment",
            address="Cedar Lane",
            description="Two bedrooms overlooking the garden.",
            bedrooms=2,
            bathrooms=1,
            area_sqft=920,
            available_from=timezone.localdate(),
            monthly_rent=18000,
            service_charge=1500,
            deposit=36000,
            conditions="One year lease.",
            contact_name="Viewing desk",
            contact_phone="01700 000000",
            **{
                "faq-TOTAL_FORMS": "1",
                "faq-INITIAL_FORMS": "0",
                "faq-0-question": "Is there parking?",
                "faq-0-answer": "One space is available.",
            },
        )

    def publish(self, **extra):
        return self.client.post(reverse("rental_new"), dict(self.data, **extra))

    def test_full_lifecycle_and_society_visibility(self):
        photo = BytesIO()
        Image.new("RGB", (20, 20)).save(photo, "PNG")
        result = self.publish(
            photo_upload=SimpleUploadedFile("cover.png", photo.getvalue()),
            video_upload=SimpleUploadedFile(
                "tour.mp4", b"\x00\x00\x00\x18ftypisom" + bytes(40)
            ),
        )
        ad = RentalListing.objects.get()
        detail = reverse("rental_detail", args=[ad.pk])
        self.assertRedirects(result, detail)
        self.assertContains(self.client.get(detail), "One space is available.")
        edit = reverse("rental_edit", args=[ad.pk])
        withdraw = reverse("rental_withdraw", args=[ad.pk])
        self.client.force_login(self.tech)
        self.assertContains(
            self.client.get(reverse("rental_board"), {"q": "Cedar"}), ad.title
        )
        self.assertNotContains(
            self.client.get(reverse("rental_board"), {"q": "Unknown"}), ad.title
        )
        self.assertEqual(self.client.post(edit, self.data).status_code, 403)
        for kind, mime in [("photo", "image/jpeg"), ("video", "video/mp4")]:
            response = self.client.get(reverse("rental_media", args=[ad.pk, kind]))
            self.assertEqual(response["Content-Type"], mime)
            response.close()
        video_url = reverse("rental_media", args=[ad.pk, "video"])
        part = self.client.get(video_url, HTTP_RANGE="bytes=4-7")
        self.assertEqual(part.status_code, 206)
        self.assertEqual(b"".join(part.streaming_content), b"ftyp")
        self.assertEqual(
            self.client.get(video_url, HTTP_RANGE="bytes=1000-").status_code, 416
        )
        self.client.force_login(self.neighbor)
        self.assertEqual(self.client.get(detail).status_code, 200)
        self.assertEqual(self.client.post(withdraw).status_code, 404)
        self.assertEqual(self.client.get(edit).status_code, 404)
        self.client.force_login(self.manager)
        self.assertRedirects(
            self.client.post(
                edit,
                dict(
                    self.data,
                    monthly_rent=19000,
                    revision=ad.version,
                    **{"faq-INITIAL_FORMS": "1", "faq-0-DELETE": "on"},
                ),
            ),
            detail,
        )
        ad.refresh_from_db()
        self.assertEqual(ad.monthly_rent, 19000)
        self.assertTrue(ad.cover and ad.video)
        self.assertEqual(ad.faqs, [])
        self.assertEqual(self.client.get(withdraw).status_code, 405)
        self.client.post(withdraw)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("rental_media", args=[ad.pk, "video"])).status_code,
            404,
        )
        self.assertNotContains(self.client.get(reverse("rental_board")), ad.title)
        self.assertContains(self.client.get(reverse("rental_manage")), "Withdrawn")
        self.client.logout()
        self.assertEqual(self.client.get(reverse("rental_board")).status_code, 200)

    def test_only_available_units_and_automatic_withdrawal(self):
        form = self.client.get(reverse("rental_new")).context["form"]
        self.assertEqual(list(form.fields["unit"].queryset), [self.unit])
        for unit in (self.remote, self.archived, self.occupied):
            self.assertIn("unit", self.publish(unit=unit.pk).context["form"].errors)
        self.assertFalse(RentalListing.objects.exists())
        self.assertEqual(self.publish().status_code, 302)
        self.assertIn("unit", self.publish().context["form"].errors)
        ad = RentalListing.objects.get()
        change_occupancy(self.manager, self.resident, self.unit)
        ad.refresh_from_db()
        self.assertFalse(ad.published)
        self.assertEqual(
            self.client.get(reverse("rental_detail", args=[ad.pk])).status_code, 404
        )
        change_occupancy(self.manager, self.resident)
        self.assertNotContains(self.client.get(reverse("rental_board")), ad.title)
        self.assertEqual(self.publish().status_code, 302)

    def test_validation_and_dashboard_entry(self):
        self.assertContains(
            self.client.get(reverse("dashboard")), reverse("rental_new")
        )
        response = self.publish(
            monthly_rent=0,
            video_upload=SimpleUploadedFile("tour.mp4", b"invalid"),
            **{"faq-0-answer": ""},
        )
        self.assertIn("monthly_rent", response.context["form"].errors)
        self.assertIn("video_upload", response.context["form"].errors)
        self.assertIn("answer", response.context["faqs"].forms[0].errors)
        self.assertFalse(RentalListing.objects.exists())
        self.client.force_login(self.resident)
        self.assertEqual(self.publish().status_code, 403)

    def test_partial_draft_preview_gallery_and_publication(self):
        image = BytesIO()
        Image.new("RGB", (30, 20)).save(image, "PNG")
        draft = {
            "unit": self.unit.pk,
            "intent": "preview",
            "faq-TOTAL_FORMS": 1,
            "faq-INITIAL_FORMS": 0,
            "faq-0-question": "Parking?",
            "gallery_uploads": SimpleUploadedFile("room.png", image.getvalue()),
        }
        response = self.client.post(reverse("rental_new"), draft)
        listing = RentalListing.objects.get()
        self.assertRedirects(response, reverse("rental_preview", args=[listing.pk]))
        self.assertTrue(listing.draft)
        photo = listing.gallery.get()
        public_photo = reverse("rental_gallery", args=[listing.pk, photo.pk])
        draft_photo = reverse("preview_gallery", args=[listing.pk, photo.pk])
        self.assertEqual(self.client.get(draft_photo).status_code, 200)
        self.client.logout()
        self.assertEqual(
            self.client.get(reverse("rental_detail", args=[listing.pk])).status_code,
            404,
        )
        self.assertEqual(self.client.get(public_photo).status_code, 404)
        self.assertEqual(self.client.get(draft_photo).status_code, 404)
        self.client.force_login(self.neighbor)
        self.assertEqual(self.client.get(response.url).status_code, 404)
        self.client.force_login(self.manager)
        edit = reverse("rental_edit", args=[listing.pk])
        self.assertContains(self.client.get(edit), "django_ckeditor_5/dist/bundle.js")
        self.assertEqual(
            self.client.post(
                edit,
                {
                    "unit": self.unit.pk,
                    "revision": 1,
                    "faq-TOTAL_FORMS": "0",
                    "faq-INITIAL_FORMS": "0",
                },
            ).status_code,
            200,
        )
        self.assertRedirects(
            self.client.post(
                edit,
                dict(
                    self.data,
                    revision=1,
                    description='<p class="unneeded"><strong>Sunny home</strong></p>',
                ),
            ),
            reverse("rental_detail", args=[listing.pk]),
        )
        self.client.logout()
        detail = self.client.get(reverse("rental_detail", args=[listing.pk]))
        self.assertContains(detail, "<p><strong>Sunny home</strong></p>", html=True)
        self.assertContains(detail, public_photo)
        self.assertEqual(self.client.get(public_photo).status_code, 200)
        self.assertEqual(self.client.get(draft_photo).status_code, 404)
        self.assertContains(
            self.client.get(reverse("rental_board")), listing.unit.building.name
        )

    def test_total_budget_bedrooms_and_move_in(self):
        self.publish()
        self.client.logout()
        board = reverse("rental_board")
        for query in ({"budget": 19499}, {"beds": 3}, {"move_in": "2020-01-01"}):
            self.assertNotContains(self.client.get(board, query), self.data["title"])
        response = self.client.get(
            board, {"budget": 19500, "beds": 2, "move_in": timezone.localdate()}
        )
        self.assertContains(response, self.data["title"])
        self.assertContains(response, "৳19,500")

    def test_public_renter_guide_contacts_and_sorting(self):
        self.publish(available_from=timezone.localdate() + timedelta(days=10))
        first = RentalListing.objects.get()
        other_unit = Unit.objects.create(building=self.a, number="A4")
        self.publish(
            unit=other_unit.pk,
            title="Garden flat",
            monthly_rent=17000,
            service_charge=4000,
        )
        second = RentalListing.objects.get(unit=other_unit)
        self.client.logout()
        board = reverse("rental_board")
        for sort, expected in [
            ("rent", [first, second]),
            ("available", [second, first]),
            ("newest", [second, first]),
        ]:
            response = self.client.get(board, {"sort": sort, "q": "Cedar"})
            self.assertEqual(list(response.context["page_obj"]), expected)
        self.assertContains(self.client.get(reverse("rental_guide")), 'id="privacy"')
        contacts = reverse("rental_contacts")
        self.assertContains(
            self.client.get(contacts),
            reverse("rental_detail", args=[first.pk]) + "#viewing",
        )
        RentalListing.objects.filter(pk=first.pk).update(published=False)
        self.assertNotContains(self.client.get(contacts), first.title)

    def test_contact_page_enquiry_and_viewing_actions(self):
        self.publish(contact_phone="00000000000")
        listing = RentalListing.objects.get()
        self.client.logout()
        url = reverse("rental_contacts")
        response = self.client.get(url)
        self.assertNotContains(response, "tel:00000000000")
        self.assertContains(
            response, reverse("rental_detail", args=[listing.pk]) + "#viewing"
        )
        listing.contact_phone = "+880 1700-123456"
        listing.save(update_fields=["contact_phone"])
        self.assertContains(self.client.get(url), 'href="tel:+8801700123456"')
        data = {
            "name": "Sam",
            "email": "invalid",
            "message": "Question about the portal",
        }
        invalid = self.client.post(url, data)
        self.assertIn("email", invalid.context["enquiry_form"].errors)
        self.assertFalse(ContactEnquiry.objects.exists())
        response = self.client.post(
            url, dict(data, email="sam@example.test"), follow=True
        )
        self.assertRedirects(response, url)
        self.assertContains(response, "Your message has been received")
        self.assertEqual(ContactEnquiry.objects.get().message, data["message"])
        self.assertNotContains(self.client.get(url), "sam@example.test")

    def test_stale_edit_and_archive(self):
        self.publish()
        listing = RentalListing.objects.get()
        edit = reverse("rental_edit", args=[listing.pk])
        self.assertEqual(
            self.client.post(
                edit, dict(self.data, revision=1, monthly_rent=21000)
            ).status_code,
            302,
        )
        stale = self.client.post(
            edit, dict(self.data, revision=1, conditions="Different lease")
        )
        self.assertContains(stale, "Reload the saved version")
        listing.refresh_from_db()
        self.assertEqual(listing.monthly_rent, 21000)
        self.unit.active = False
        self.unit.save()
        self.unit.active = True
        self.unit.save()
        self.assertNotContains(self.client.get(reverse("rental_board")), listing.title)

    def test_guest_viewing_and_scoped_management(self):
        self.publish()
        listing = RentalListing.objects.get()
        url = reverse("rental_detail", args=[listing.pk])
        visits = reverse("rental_viewings", args=[listing.pk])
        self.client.logout()
        from datetime import timedelta

        payload = {
            "name": "Visitor Example",
            "phone": "01700 222222",
            "preferred_at": (timezone.localtime() + timedelta(days=1)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
        }
        self.assertRedirects(self.client.post(url, payload), url)
        self.client.post(url, payload)
        visit = listing.viewings.get()
        self.assertNotContains(self.client.get(url), payload["phone"])
        self.client.force_login(self.neighbor)
        self.assertEqual(self.client.get(visits).status_code, 404)
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(visits), payload["name"])
        self.assertRedirects(
            self.client.post(visits, {"visit": visit.pk, "status": "confirmed"}), visits
        )
        visit.refresh_from_db()
        self.assertEqual(visit.status, "confirmed")

    def test_public_home_and_manager_navigation(self):
        self.publish()
        detail = reverse("rental_detail", args=[RentalListing.objects.get().pk])
        self.assertEqual(reverse("rental_board"), "/")
        self.assertRedirects(self.client.get("/to-let/?beds=2"), "/?beds=2")
        for user in (None, self.resident, self.tech, self.manager):
            if user is None:
                self.client.logout()
            else:
                self.client.force_login(user)
            for path in ("/", detail):
                with self.subTest(user=user, path=path):
                    response = self.client.get(path)
                    self.assertContains(response, self.data["title"])
                    for name in ("dashboard", "rental_new"):
                        link = f'href="{reverse(name)}"'
                        if user == self.manager:
                            self.assertContains(response, link)
                        else:
                            self.assertNotContains(response, link)
