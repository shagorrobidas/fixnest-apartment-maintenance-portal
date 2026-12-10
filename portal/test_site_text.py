from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from .models import SiteText, User


class WebsiteTextTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(
            "editor", "editor@example.test", "secret"
        )
        cls.staff = User.objects.create_user(
            "staff", email="staff@example.test", is_staff=True
        )
        cls.staff.user_permissions.add(
            Permission.objects.get(codename="change_sitetext")
        )

    def test_edit_publish_escape_and_restore(self):
        self.client.force_login(self.admin)
        item = SiteText.objects.get(section="rentals_contacts", key="contact_us")
        edit = reverse("admin:portal_sitetext_change", args=[item.pk])
        self.assertContains(
            self.client.get(reverse("admin:index")), "Society administration"
        )
        self.assertContains(
            self.client.get(
                reverse("admin:portal_sitetext_changelist"), {"q": "Contact us"}
            ),
            item.original,
        )
        self.assertContains(self.client.get(edit), "মূল লেখা")
        self.assertEqual(
            self.client.post(edit, {"replacement": "যোগাযোগ <b>করুন</b>"}).status_code,
            302,
        )
        self.client.logout()
        self.assertContains(
            self.client.get(reverse("rental_contacts")), "যোগাযোগ &lt;b&gt;করুন&lt;/b&gt;"
        )
        self.client.force_login(self.admin)
        self.client.post(edit, {"replacement": ""})
        self.assertContains(
            self.client.get(reverse("rental_contacts")), "<h1>Contact us</h1>"
        )

    def test_directory_page_search_and_published_filter(self):
        self.client.force_login(self.admin)
        url = reverse("admin:portal_sitetext_changelist")
        item = SiteText.objects.get(section="rentals_contacts", key="contact_us")
        directory = self.client.get(url)
        self.assertContains(directory, "?page_area=rentals_contacts")
        self.assertNotContains(directory, 'class="desk-results"')
        item.replacement = "আমাদের সঙ্গে যোগাযোগ"
        item.save()
        result = self.client.get(
            url, {"page_area": item.section, "q": item.replacement, "modified": "1"}
        )
        self.assertEqual([obj for obj, area in result.context["entries"]], [item])
        self.assertContains(result, "_changelist_filters=")
        self.assertContains(result, item.replacement)
        empty = self.client.get(url, {"page_area": "dashboard", "q": item.replacement})
        self.assertContains(empty, "কোনো লেখা পাওয়া যায়নি")

    def test_admin_content_permissions(self):
        self.client.force_login(self.staff)
        item = SiteText.objects.first()
        edit = reverse("admin:portal_sitetext_change", args=[item.pk])
        self.assertEqual(
            self.client.get(reverse("admin:portal_sitetext_changelist")).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(edit, {"replacement": "hidden"}).status_code, 403
        )
        self.assertEqual(
            self.client.get(
                reverse("admin:portal_rentallisting_changelist")
            ).status_code,
            403,
        )

    def test_form_labels_dashboard_and_validation(self):
        SiteText.objects.filter(section="interface", original="Your name").update(
            replacement="আপনার নাম"
        )
        SiteText.objects.filter(
            section="interface", original="This field is required."
        ).update(replacement="এই ঘরটি পূরণ করুন।")
        response = self.client.post(reverse("rental_contacts"), {})
        self.assertContains(response, "আপনার নাম")
        self.assertContains(response, "এই ঘরটি পূরণ করুন।")
        SiteText.objects.filter(section="dashboard", key="a_better_kept_home").update(
            replacement="আমার বাসা"
        )
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("dashboard")), "আমার বাসা")

    def test_edit_listing_copy_and_faqs_without_overwriting_manager_changes(self):
        from .models import Building, RentalListing, Unit

        self.client.force_login(self.admin)
        unit = Unit.objects.create(
            building=Building.objects.create(name="Maple"), number="A1"
        )
        listing = RentalListing.objects.create(
            unit=unit,
            posted_by=self.admin,
            title="Maple flat",
            published=False,
            draft=True,
        )
        url = reverse("admin:portal_rentallisting_change", args=[listing.pk])
        self.assertContains(self.client.get(url), "data-faq-editor")
        payload = {
            "title": "বাগানের পাশে বাসা",
            "faqs_question": ["Parking?"],
            "faqs_answer": ["One space"],
            "revision": listing.version,
        }
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        listing.refresh_from_db()
        self.assertEqual(listing.title, payload["title"])
        self.assertEqual(
            listing.faqs, [{"question": "Parking?", "answer": "One space"}]
        )
        self.assertContains(
            self.client.post(url, dict(payload, title="Stale")), "Reload the page"
        )
        listing.refresh_from_db()
        self.assertEqual(listing.title, payload["title"])
