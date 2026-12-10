import tempfile
from io import BytesIO

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import Building, Occupancy, PersonProfile, Unit, User


class PersonProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.building = Building.objects.create(name="Elm Court")
        cls.other = Building.objects.create(name="Maple Court")
        cls.manager = User.objects.create_user(
            "manager", email="manager@example.test", role="manager"
        )
        cls.manager.buildings.add(cls.building)
        cls.unit = Unit.objects.create(building=cls.building, number="1A")
        cls.other_unit = Unit.objects.create(building=cls.other, number="2A")

    def setUp(self):
        self.client.force_login(self.manager)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(
            override_settings(
                MEDIA_ROOT=directory.name,
                EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            )
        )
        self.common = dict(
            name="New Person",
            email="person@example.test",
            phone="01700 000000",
            emergency_name="Contact Person",
            emergency_phone="+880 1800 000000",
            building=self.building.pk,
        )
        self.resident = dict(
            self.common,
            present_address="Elm Court",
            permanent_address="North Street",
            household_size=3,
            unit=self.unit.pk,
            document_type="birth",
            document_number="0001234",
        )

    def photo(self):
        image = BytesIO()
        Image.new("RGB", (8, 8)).save(image, "PNG")
        return SimpleUploadedFile(
            "sample.png", image.getvalue(), content_type="image/png"
        )

    def test_resident_creation_and_private_images(self):
        response = self.client.post(
            reverse("add_resident"),
            dict(
                self.resident,
                portrait=self.photo(),
                document_photo=self.photo(),
                role="manager",
            ),
        )
        profile = PersonProfile.objects.get()
        self.assertRedirects(
            response, reverse("person_profile", args=[profile.user_id])
        )
        self.assertEqual(profile.user.role, "resident")
        self.assertTrue(profile.user.must_change_password)
        self.assertTrue(profile.user.has_usable_password())
        self.assertEqual(profile.document_number, "0001234")
        self.assertEqual(Occupancy.objects.get(resident=profile.user).unit, self.unit)
        self.assertEqual(mail.outbox[0].to, [self.common["email"]])
        self.assertContains(
            self.client.get(response.url), self.resident["permanent_address"]
        )
        url = reverse("profile_image", args=[profile.user_id, "document_photo"])
        file = self.client.get(url)
        self.assertIn("no-store", file["Cache-Control"])
        self.assertTrue(b"".join(file.streaming_content).startswith(b"\xff\xd8"))
        outsider = User.objects.create_user(
            "elsewhere", email="other@example.test", role="manager"
        )
        outsider.buildings.add(self.other)
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(response.url).status_code, 404)
        self.client.force_login(profile.user)
        self.assertRedirects(self.client.get(url), reverse("password_change"))
        password = next(
            line.split(": ", 1)[1]
            for line in mail.outbox[0].body.splitlines()
            if line.startswith("Temporary password: ")
        )
        self.assertRedirects(
            self.client.post(
                reverse("password_change"),
                {
                    "old_password": password,
                    "new_password1": "Private_new_password_239",
                    "new_password2": "Private_new_password_239",
                },
            ),
            reverse("dashboard"),
        )
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(reverse("add_technician")).status_code, 403)

    def test_separate_forms_and_technician(self):
        self.assertContains(
            self.client.get(reverse("dashboard")), reverse("add_resident")
        )
        self.assertContains(
            self.client.get(reverse("people")), reverse("add_technician")
        )
        resident_form = self.client.get(reverse("add_resident")).context["form"]
        self.assertFalse(resident_form.is_bound)
        self.assertNotIn("experience_years", resident_form.fields)
        tech_form = self.client.get(reverse("add_technician")).context["form"]
        self.assertNotIn("household_size", tech_form.fields)
        data = dict(
            self.common,
            specialty="Electrical, HVAC",
            experience_years=0,
            document_photo=self.photo(),
        )
        result = self.client.post(reverse("add_technician"), data)
        profile = PersonProfile.objects.get()
        self.assertEqual(profile.user.role, "technician")
        self.assertEqual(profile.user.specialty, data["specialty"])
        self.assertEqual(profile.experience_years, 0)
        self.assertEqual(profile.document_type, "nid")
        self.assertContains(self.client.get(result.url), "Electrical, HVAC")
        self.assertFalse(Occupancy.objects.exists())

    def test_invalid_inputs_do_not_create_accounts(self):
        cases = [
            ("unit", self.other_unit.pk),
            ("building", self.other.pk),
            ("household_size", 0),
            ("phone", "invalid"),
            ("document_type", ""),
            ("document_photo", SimpleUploadedFile("fake.jpg", b"broken")),
        ]
        for key, value in cases:
            with self.subTest(key=key):
                response = self.client.post(
                    reverse("add_resident"), dict(self.resident, **{key: value})
                )
                self.assertIn(key, response.context["form"].errors)
        self.assertFalse(PersonProfile.objects.exists())
        self.assertFalse(User.objects.filter(email=self.common["email"]).exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_document_request_to_self_service_submission(self):
        resident = User.objects.create_user(
            "legacy", email="legacy@example.test", role="resident"
        )
        resident.buildings.add(self.building)
        url = reverse("request_document", args=[resident.pk])
        for item in ("document_photo", "document_photo", "portrait"):
            self.client.post(
                url, {"item": item, "note": "Please upload a clear photo."}
            )
        self.assertEqual(resident.document_requests.count(), 2)
        self.client.force_login(resident)
        self.assertContains(self.client.get(reverse("dashboard")), "2 profile items")
        self.assertContains(
            self.client.get(reverse("my_profile")), "Please upload a clear photo."
        )
        edit = reverse("edit_my_profile")
        payload = {
            "first_name": "Updated",
            "phone": "01234567890",
            "document_type": "birth",
            "role": "manager",
            "building": self.other.pk,
            "email": "changed@example.test",
        }
        self.client.post(
            edit, dict(payload, document_upload=SimpleUploadedFile("x.jpg", b"bad"))
        )
        self.assertEqual(
            resident.document_requests.filter(submitted_at=None).count(), 2
        )
        self.assertRedirects(
            self.client.post(edit, dict(payload, document_upload=self.photo())),
            reverse("my_profile"),
        )
        resident.refresh_from_db()
        self.assertEqual(resident.email, "legacy@example.test")
        self.assertEqual(resident.role, "resident")
        self.assertEqual(resident.first_name, "Updated")
        self.assertEqual(resident.person_profile.phone, payload["phone"])
        self.assertFalse(resident.buildings.filter(pk=self.other.pk).exists())
        self.assertEqual(
            list(
                resident.document_requests.filter(submitted_at=None).values_list(
                    "item", flat=True
                )
            ),
            ["portrait"],
        )
        image_url = reverse("my_profile_image", args=["document_photo"])
        self.assertContains(self.client.get(reverse("my_profile")), image_url)
        response = self.client.get(image_url)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(b"".join(response.streaming_content).startswith(b"\xff\xd8"))
        old_photo = resident.person_profile.document_photo.name
        self.client.post(edit, payload)
        resident.refresh_from_db()
        self.assertEqual(resident.person_profile.document_photo.name, old_photo)
        self.assertEqual(self.client.post(url, {"item": "portrait"}).status_code, 403)
        self.client.force_login(self.manager)
        self.assertContains(
            self.client.get(reverse("person_profile", args=[resident.pk])), "Submitted"
        )
        self.client.post(url, {"item": "document_photo"})
        self.assertEqual(resident.document_requests.count(), 2)
        resident.buildings.set([self.other])
        self.assertEqual(
            self.client.post(url, {"item": "document_number"}).status_code, 404
        )

    def test_self_edit_technician_manager_and_guest(self):
        tech = User.objects.create_user(
            "technician", email="tech@example.test", role="technician"
        )
        self.client.force_login(tech)
        edit = reverse("edit_my_profile")
        form = self.client.get(edit).context["form"]
        self.assertNotIn("household_size", form.fields)
        self.assertRedirects(
            self.client.post(
                edit,
                {
                    "first_name": "Sam",
                    "specialty": "Electrical",
                    "experience_years": 0,
                    "document_number": "0001",
                },
            ),
            reverse("my_profile"),
        )
        tech.refresh_from_db()
        self.assertEqual(tech.specialty, "Electrical")
        self.assertEqual(tech.person_profile.document_type, "nid")
        self.client.force_login(self.manager)
        self.assertNotIn(
            "document_upload", self.client.get(edit).context["form"].fields
        )
        self.assertRedirects(
            self.client.post(edit, {"first_name": "Manager"}), reverse("my_profile")
        )
        self.client.logout()
        self.assertRedirects(self.client.get(edit), "/login/?next=" + edit)
