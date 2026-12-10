import secrets
from contextlib import ExitStack
from pathlib import Path

from django.core.files import File
from datetime import timedelta

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from portal.models import (
    Announcement,
    Building,
    BuildingLocation,
    Category,
    ContactEnquiry,
    DirectMessage,
    DocumentRequest,
    Event,
    MaintenanceIncident,
    Notification,
    Occupan/cy,
    PersonProfile,
    RentalListing,
    Ticket,
    Unit,
    User,
    ViewingRequest,
    Attachment,
    NoticeDraft,
    NoticeTemplate,
    RentalPhoto,
)
from portal.announcement_templates import (
    FLAT_REPAIR_APPOINTMENT_TEMPLATE,
    MIRPUR_NOTICE_TEMPLATES,
)
from portal.incidents import record_update
from portal.services import transition
from .seed_full_demo import panel_diagram
from .seed_university_demo import demo_document, floor_plan


NAMES = [
    "তানিয়া রহমান",
    "আসিফ মাহমুদ",
    "ফারিহা ইসলাম",
    "শাহেদ হাসান",
    "মুনতাহা নূর",
    "রাশেদ কবির",
    "নাবিলা আক্তার",
    "তৌহিদ আলম",
    "সাবিহা ইয়াসমিন",
    "রায়হান আহমেদ",
    "মাহির চৌধুরী",
    "তাসনিম সুলতানা",
    "ইমরান করিম",
    "মায়িশা হক",
    "ফারহান রশিদ",
    "শারমিন সিদ্দিকা",
    "সাদমান হোসেন",
    "নুসরাত জাহান",
    "আদনান খান",
    "রুবাইয়া আক্তার",
    "জুবায়ের সাকিব",
    "সুমাইয়া বিনতে আলী",
    "আরিফুল হক",
    "সাবরিনা নওশীন",
]
BUILDINGS = ["শিউলি নিবাস", "কদম ভিলা", "বকুল ভবন"]
EXTRA_BUILDINGS = [
    "কৃষ্ণচূড়া নিবাস",
    "পদ্মা ভবন",
    "মেঘনা আবাস",
    "পলাশ নীড়",
    "সুরমা ভিলা",
    "চন্দ্রিমা ভবন",
    "মাধবীলতা নিবাস",
    "শাপলা ভিলা",
    "নীলিমা আবাস",
]
FAMILY_NAMES = ["মজুমদার", "তালুকদার", "সিকদার"]
ISSUES = [
    ("প্লাম্বিং", "বেসিনের নিচে পানি পড়ছে", "কল বন্ধ করার পরও সরবরাহ পাইপের সংযোগ ভিজে যাচ্ছে।"),
    ("বিদ্যুৎ", "সিঁড়ির আলো জ্বলছে না", "সন্ধ্যার পর এই তলার ল্যান্ডিং অন্ধকার থাকে।"),
    ("সাধারণ মেরামত", "বারান্দার ছিটকিনি আটকে গেছে", "দরজা বন্ধ করতে ছিটকিনি হাতে তুলে ধরতে হয়।"),
    ("প্লাম্বিং", "বাথরুমের ড্রেনে পানি জমছে", "গোসলের পরে পানি নামতে প্রায় দশ মিনিট লাগে।"),
    ("বিদ্যুৎ", "কলিংবেল কাজ করছে না", "বাইরের সুইচ চাপলে ঘরের ঘণ্টা বাজে না।"),
    ("সাধারণ মেরামত", "জানালার রোলার নষ্ট", "বসার ঘরের স্লাইডিং জানালাটি পুরোপুরি খোলা যায় না।"),
    ("প্লাম্বিং", "ফ্লাশ ট্যাংক ভরছে না", "ট্যাংকে পানি খুব ধীরে ঢুকছে। ইনলেট ভালভ পরীক্ষা দরকার।"),
]


class Command(BaseCommand):
    help = "Create or complete the local Mirpur Eastern Housing presentation dataset."

    def handle(self, *args, **options):
        with ExitStack() as files:
            with transaction.atomic():
                self.seed_base()
                for start in range(0, len(EXTRA_BUILDINGS), 3):
                    names = EXTRA_BUILDINGS[start : start + 3]
                    if not Building.objects.filter(name__in=names).exists():
                        self.populate(names, len(BUILDINGS) + start)
                self.seed_report_categories()
                self.complete_presentation(files)
                self.publish_resident_notices()
                for (
                    title,
                    intro,
                    schedule,
                    place,
                    action,
                    follow_up,
                ) in MIRPUR_NOTICE_TEMPLATES:
                    message = (
                        f"<p>সম্মানিত [প্রাপক],</p><p>{intro}</p>"
                        f"<ul><li><strong>তারিখ ও সময়:</strong> {schedule}</li>"
                        f"<li><strong>স্থান:</strong> {place}</li></ul>"
                        f"<h4>করণীয়</h4><p>{action}</p><p>{follow_up}</p>"
                    )
                    NoticeTemplate.objects.get_or_create(
                        title=title, defaults={"message": message}
                    )
                NoticeTemplate.objects.get_or_create(
                    title=FLAT_REPAIR_APPOINTMENT_TEMPLATE["title"],
                    defaults={"message": FLAT_REPAIR_APPOINTMENT_TEMPLATE["message"]},
                )
                call_command("sync_website_text", stdout=self.stdout)
            files.pop_all()

    def residential_units(self, building, block):
        # Floor zero is the common entrance. Residential floors each have two flats.
        BuildingLocation.objects.get_or_create(building=building, block=block, floor=0)
        units = []
        for floor in range(1, 6):
            for door in (1, 2):
                number = f"{floor}0{door}"
                unit, _ = Unit.objects.get_or_create(
                    building=building,
                    number=number,
                    defaults={"block": block, "floor": floor},
                )
                units.append(unit)
        return units

    def seed_base(self):
        if not settings.DEBUG:
            raise CommandError("Only available in local demo mode.")
        if (
            Building.objects.filter(name__in=BUILDINGS).count() == 3
            and User.objects.filter(username="mirpur-manager").exists()
        ):
            for block, name in zip("ABC", BUILDINGS):
                self.residential_units(Building.objects.get(name=name), block)
            self.stdout.write("Mirpur base records found. Checking presentation data.")
            return
        if (
            Building.objects.exists()
            or User.objects.exclude(is_superuser=True).exists()
        ):
            raise CommandError("Use a fresh migrated demo database.")
        self.populate(BUILDINGS, 0)

    def populate(self, names, offset):
        now = timezone.now()
        today = timezone.localdate(now)
        buildings = [Building.objects.create(name=name) for name in names]
        credentials = []

        def account(username, name, role, scope, *, admin=False, specialty=""):
            password = secrets.token_urlsafe(15)
            user = User.objects.create_user(
                username=username,
                password=password,
                first_name=name,
                email=f"{username}@example.test",
                role=role,
                specialty=specialty,
                is_staff=admin,
                is_superuser=admin,
            )
            user.buildings.set(scope)
            credentials.append((username, password))
            return user

        if offset:
            manager = User.objects.get(username="mirpur-manager")
            manager.buildings.add(*buildings)
            User.objects.get(username="mirpur-admin").buildings.add(*buildings)
        else:
            account("mirpur-admin", "ডেমো প্রশাসক", "manager", buildings, admin=True)
            manager = account("mirpur-manager", "নাদিয়া সুলতানা", "manager", buildings)
        techs = [
            account(
                f"mirpur-tech-{offset + i + 1}",
                name
                if not offset
                else name.split()[0] + " " + FAMILY_NAMES[offset // 3 - 1],
                "technician",
                [building],
                specialty="Building maintenance",
            )
            for i, (name, building) in enumerate(
                zip(["সোহেল মিয়া", "জসিম উদ্দিন", "রফিকুল ইসলাম"], buildings)
            )
        ]
        categories = {
            name: Category.objects.get_or_create(name=name)[0]
            for name in dict.fromkeys(row[0] for row in ISSUES)
        }
        households = []
        for index, building in enumerate(buildings):
            for position, unit in enumerate(
                self.residential_units(building, chr(ord("A") + offset + index))
            ):
                number = unit.number
                address = f"{building.name}, ব্লক {unit.block}, মিরপুর ইস্টার্ন হাউজিং, ঢাকা"
                if position < 8:
                    n = len(households)
                    name = (
                        NAMES[n]
                        if not offset
                        else NAMES[n].split()[0] + " " + FAMILY_NAMES[offset // 3 - 1]
                    )
                    person = account(
                        f"mirpur-resident-{offset * 8 + n + 1:02}",
                        name,
                        "resident",
                        [building],
                    )
                    Occupancy.objects.create(
                        unit=unit,
                        resident=person,
                        starts=today - timedelta(days=50 + 13 * n),
                    )
                    PersonProfile.objects.create(
                        user=person,
                        present_address=f"{address}, ফ্ল্যাট {number}",
                        household_size=2 + n % 4,
                        phone="00000000000",
                    )
                    households.append((person, unit))
                else:
                    beds = 2 + (index + position) % 2
                    listed = position == 8 or index == 0
                    rent = (
                        17000 + 3500 * (beds - 2) + 1200 * index + 500 * (position - 8)
                    )
                    listing = RentalListing.objects.create(
                        unit=unit,
                        posted_by=manager,
                        title=f"{building.name} · {beds} শয়নকক্ষের ফ্ল্যাট {number}",
                        address=address,
                        bedrooms=beds,
                        bathrooms=2,
                        area_sqft=920 + 220 * (beds - 2) + 35 * index,
                        monthly_rent=rent,
                        service_charge=2200 + 200 * index,
                        deposit=rent * 2,
                        published=listed,
                        draft=not listed,
                        available_from=today + timedelta(days=7 * index),
                        description="আলাদা বসার ও খাবারের ঘর, বারান্দা এবং ছাদে কাপড় শুকানোর জায়গা আছে।",
                        amenities="লিফট, কেয়ারটেকার ও সাধারণ স্থানে জেনারেটর",
                        conditions="বিদ্যুৎ ও গ্যাসের বিল পৃথক।",
                        contact_name=str(manager),
                        contact_phone="00000000000",
                        viewing_hours="শুক্রবার বিকেল ৪টা থেকে ৬টা",
                    )
                    if listed:
                        friday = today + timedelta(days=(4 - today.weekday()) % 7 or 7)
                        visit_time = timezone.localtime(now).replace(
                            year=friday.year,
                            month=friday.month,
                            day=friday.day,
                            hour=16,
                            minute=30,
                            second=0,
                            microsecond=0,
                        )
                        ViewingRequest.objects.create(
                            listing=listing,
                            name=["মিলি করিম", "ফয়সাল নূর", "তিথি হক"][index],
                            phone="00000000000",
                            preferred_at=visit_time,
                            status=["pending", "confirmed", "declined"][index],
                        )

        tickets = []
        for n, (person, unit) in enumerate(households):
            category, title, detail = ISSUES[n % len(ISSUES)]
            if n < 2:
                category, title, detail = (
                    "প্লাম্বিং",
                    "সকালে পানির চাপ কম",
                    "রান্নাঘর ও বাথরুমে একই সময়ে চাপ কমে যায়।",
                )
            ticket = Ticket.objects.create(
                reporter=person,
                unit=unit,
                category=categories[category],
                title=title,
                description=detail,
            )
            tickets.append(ticket)
            submitted = now - timedelta(days=2 + n % 9)
            Ticket.objects.filter(pk=ticket.pk).update(created_at=submitted)
            event = Event.objects.create(
                ticket=ticket, actor=person, label="সমস্যা জানানো হয়েছে"
            )
            Event.objects.filter(pk=event.pk).update(created_at=submitted)
            Notification.objects.create(ticket=ticket, recipient=manager, text=title)
            if n < 2:
                continue
            stage = n % 7
            tech = techs[n // 8]
            if stage == 6:
                transition(
                    person,
                    ticket.pk,
                    "cancel",
                    {"note": "একই বিষয়ে আগে রিপোর্ট করা হয়েছে।"},
                )
            elif stage:
                transition(
                    manager,
                    ticket.pk,
                    "assign",
                    {
                        "assignee": tech,
                        "priority": "high" if stage == 2 else "normal",
                        "due_at": now + timedelta(days=-1 if stage == 2 else 3),
                    },
                )
                if stage >= 2:
                    transition(tech, ticket.pk, "start", {})
                if stage >= 3:
                    transition(
                        tech,
                        ticket.pk,
                        "resolve",
                        {"note": f"{title} — মেরামতের পরে কার্যকারিতা পরীক্ষা করা হয়েছে।"},
                    )
                if stage == 4:
                    transition(person, ticket.pk, "close", {})
                if stage == 5:
                    transition(
                        person,
                        ticket.pk,
                        "reopen",
                        {"note": "ব্যবহারের সময় সমস্যাটি আবার দেখা দিয়েছে।"},
                    )

        job = MaintenanceIncident.objects.create(
            building=buildings[0], title="পানির পাম্পে চাপ কমে যাওয়া", assignee=techs[0]
        )
        record_update(
            job,
            tickets[:2],
            manager,
            "দুটি ফ্ল্যাটের রিপোর্ট একত্র করা হয়েছে",
            link=True,
            notify_tech=True,
        )
        notice = Announcement.objects.create(
            author=manager,
            title="পাম্প পরীক্ষার সময় পানি সরবরাহ",
            message=f"{buildings[0].name} এর বাসিন্দারা পানি ফেরার পরে চাপ পরীক্ষা করে জানান।",
            signed_by=str(manager),
            requires_ack=True,
        )
        notice.recipients.set(
            [
                manager,
                techs[0],
                *(
                    person
                    for person, unit in households
                    if unit.building_id == buildings[0].pk
                ),
            ]
        )
        notice.acknowledged_by.add(households[1][0])
        DirectMessage.objects.create(
            sender=manager,
            recipient=households[0][0],
            body="পাম্প পরীক্ষা করতে টেকনিশিয়ান আসছেন।",
        )
        DocumentRequest.objects.create(
            person=households[2][0],
            requested_by=manager,
            item="portrait",
            note="প্রোফাইলের ছবি দিন।",
        )
        ContactEnquiry.objects.create(
            name="দীপা ইসলাম",
            email=f"mirpur-visitor-{offset}@example.test"
            if offset
            else "mirpur-visitor@example.test",
            message="খালি ফ্ল্যাট শুক্রবার দেখা যাবে কি?",
        )
        for username, password in credentials:
            self.stdout.write(f"{username}: {password}")

    def seed_report_categories(self):
        examples = [
            (
                "লিফট",
                "লিফটের তলা নির্দেশক কাজ করছে না",
                "কেবিনের ডিসপ্লেতে তলার নম্বর দেখা যাচ্ছে না।",
            ),
            (
                "পরিচ্ছন্নতা ও বর্জ্য",
                "বর্জ্য সংগ্রহের পাত্র উপচে পড়ছে",
                "নিচতলার সংগ্রহস্থল থেকে গত দুই দিন বর্জ্য সরানো হয়নি।",
            ),
            (
                "নিরাপত্তা ও প্রবেশ নিয়ন্ত্রণ",
                "প্রধান ফটকের কার্ড রিডার সাড়া দিচ্ছে না",
                "প্রবেশকার্ড দেখালে রিডারের আলো জ্বলে না।",
            ),
            (
                "সিপেজ ও জলরোধকরণ",
                "বৃষ্টির পর জানালার পাশে পানি চুঁইয়ে পড়ছে",
                "বাইরের দেয়াল ও জানালার ফ্রেমের সংযোগে ভেজা দাগ দেখা যাচ্ছে।",
            ),
            (
                "কীটপতঙ্গ নিয়ন্ত্রণ",
                "সিঁড়িঘরে উইপোকার চিহ্ন",
                "সিঁড়ির পাশের কাঠের ফ্রেমে নতুন মাটির সরু রেখা দেখা যাচ্ছে।",
            ),
            (
                "ইন্টারকম ও যোগাযোগ",
                "ফ্ল্যাট থেকে গেটের ইন্টারকমে শব্দ যাচ্ছে না",
                "গেটের কথা শোনা যায়, কিন্তু গেট থেকে আমাদের কথা শোনা যায় না।",
            ),
        ]
        manager = User.objects.get(username="mirpur-manager")
        for number, (name, title, detail) in enumerate(examples, start=1):
            category, _ = Category.objects.get_or_create(name=name)
            person = User.objects.get(username=f"mirpur-resident-{number:02}")
            occupancy = (
                person.occupancies.filter(ends=None).select_related("unit").first()
            )
            if occupancy is None or not category.active:
                continue
            ticket, created = Ticket.objects.get_or_create(
                reporter=person,
                title=title,
                defaults={
                    "unit": occupancy.unit,
                    "category": category,
                    "description": detail,
                },
            )
            if created:
                Event.objects.create(
                    ticket=ticket, actor=person, label="সমস্যা জানানো হয়েছে"
                )
                Notification.objects.create(
                    ticket=ticket, recipient=manager, text=title
                )

    def complete_presentation(self, files):
        manager = User.objects.select_for_update().get(username="mirpur-manager")
        now = timezone.now()
        resident = User.objects.get(username="mirpur-resident-01")
        neighbor = User.objects.get(username="mirpur-resident-02")
        tech = User.objects.get(username="mirpur-tech-1")
        building = Building.objects.get(name=BUILDINGS[0])

        def save_file(field, name, content):
            field.save(name, content, save=False)
            files.callback(field.storage.delete, field.name)

        assets = Path(__file__).resolve().parents[2] / "demo_assets" / "mirpur"
        listings = (
            RentalListing.objects.filter(
                posted_by=manager,
                unit__building__name__in=BUILDINGS + EXTRA_BUILDINGS,
                unit__number__in=["501", "502"],
            )
            .select_related("unit")
            .order_by("pk")
        )
        for index, listing in enumerate(listings):
            if not listing.cover:
                with (assets / f"interior-{index % 4 + 1}.jpg").open("rb") as photo:
                    save_file(listing.cover, "interior.jpg", File(photo))
                listing.description += (
                    "<p>ইন্টেরিয়রের ছবিটি প্রেজেন্টেশনের জন্য তৈরি একটি নমুনা।</p>"
                )
                listing.save(update_fields=["cover", "description"])
            if not listing.gallery.exists():
                photo = RentalPhoto(listing=listing)
                save_file(
                    photo.image,
                    "floor-plan.jpg",
                    floor_plan(
                        listing.unit.number, listing.bedrooms, listing.area_sqft
                    ),
                )
                photo.save()
            if not listing.faqs:
                listing.faqs = [
                    {
                        "question": "সার্ভিস চার্জে কী আছে?",
                        "answer": "লিফট, নিরাপত্তা ও সাধারণ স্থান পরিষ্কারের খরচ।",
                    },
                    {
                        "question": "কীভাবে বাসা দেখতে পারি?",
                        "answer": "পছন্দের সময় দিয়ে আবেদন করুন। ম্যানেজার সময় নিশ্চিত করবেন।",
                    },
                ]
                listing.save(update_fields=["faqs"])

        for index, technician in enumerate(
            User.objects.filter(username__startswith="mirpur-tech-").order_by("pk")
        ):
            PersonProfile.objects.get_or_create(
                user=technician,
                defaults={
                    "phone": "00000000000",
                    "experience_years": 4 + index * 2,
                    "present_address": "মিরপুর ইস্টার্ন হাউজিং, ঢাকা",
                },
            )
        profile = neighbor.person_profile
        if not profile.document_photo and not profile.document_number:
            save_file(profile.document_photo, "sample-document.jpg", demo_document())
            profile.document_number = "DEMO-ID-002"
            profile.document_type = PersonProfile.Document.NID
            profile.save(
                update_fields=["document_photo", "document_number", "document_type"]
            )
            DocumentRequest.objects.create(
                person=neighbor,
                requested_by=manager,
                item="document_photo",
                submitted_at=now,
                note="হস্তান্তরের নমুনা নথি গ্রহণ করা হয়েছে।",
            )

        RentalListing.objects.get_or_create(
            unit=building.unit_set.get(number="101"),
            posted_by=manager,
            title="শিউলি নিবাস ১০১ · ভাড়া সম্পন্ন",
            defaults={
                "published": False,
                "draft": False,
                "address": "মিরপুর ইস্টার্ন হাউজিং, ঢাকা",
                "description": "বাসিন্দা ওঠার পর বিজ্ঞাপনটি প্রত্যাহার করা হয়েছে।",
                "bedrooms": 2,
                "bathrooms": 2,
                "area_sqft": 920,
                "monthly_rent": 17000,
                "service_charge": 2200,
                "deposit": 34000,
                "contact_name": str(manager),
                "contact_phone": "00000000000",
                "conditions": "বিদ্যুৎ ও গ্যাসের বিল পৃথক।",
            },
        )
        current = resident.occupancies.filter(ends=None).first()
        if current and not resident.occupancies.filter(ends__isnull=False).exists():
            Occupancy.objects.create(
                resident=resident,
                unit=building.unit_set.get(number="501"),
                starts=current.starts - timedelta(days=270),
                ends=current.starts,
            )

        for title, body, start, end in [
            (
                "লিফটের মাসিক সার্ভিসিং",
                "সার্ভিসিং চলাকালে সিঁড়ি ব্যবহার করুন। কাজ শেষে ম্যানেজার জানাবেন।",
                3,
                5,
            ),
            ("সিঁড়ির আলো পরীক্ষার ফলাফল", "সব তলার সাধারণ আলোর পরীক্ষা সম্পন্ন হয়েছে।", -8, -3),
        ]:
            notice, created = Announcement.objects.get_or_create(
                author=manager,
                title=title,
                defaults={
                    "message": body,
                    "publish_at": now + timedelta(days=start),
                    "expires_at": now + timedelta(days=end),
                    "signed_by": str(manager),
                    "issuing_office": building.name,
                },
            )
            if created:
                notice.recipients.set([manager, *building.staff.filter(is_active=True)])
        title = "ছাদের পানির ট্যাংক পরিষ্কার"
        NoticeTemplate.objects.get_or_create(
            title=title, defaults={"message": "<p>কাজের আগে পানীয় জল সংরক্ষণ করুন।</p>"}
        )
        if not NoticeDraft.objects.filter(author=manager, data__title=title).exists():
            NoticeDraft.objects.create(
                author=manager,
                data={
                    "title": title,
                    "message": "<p>কাজের সময় চূড়ান্ত হলে জানানো হবে।</p>",
                    "audience": "resident",
                    "building": str(building.pk),
                },
            )
        for sender, recipient, body, read in [
            (resident, manager, "সকাল সাতটার পর রান্নাঘরের কলেও চাপ কম ছিল।", True),
            (manager, tech, "১০১ ও ১০২ নম্বর ফ্ল্যাটের পানির চাপ একসঙ্গে পরীক্ষা করুন।", True),
            (
                tech,
                manager,
                "দুই তলার রিডিং নিয়েছি। পরের ধাপে পাম্পের ভালভ পরীক্ষা করব।",
                False,
            ),
            (tech, resident, "আজ বিকেল চারটায় চাপ পরীক্ষা করতে আসতে পারি?", False),
        ]:
            DirectMessage.objects.get_or_create(
                sender=sender, recipient=recipient, body=body, defaults={"read": read}
            )
        ticket, created = Ticket.objects.get_or_create(
            reporter=neighbor,
            title="রান্নাঘরের ক্যাবিনেটের পাল্লায় ফাটল",
            defaults={
                "unit": building.unit_set.get(number="102"),
                "category": Category.objects.get(name="সাধারণ মেরামত"),
                "description": "কবজার পাশে ফাটল থাকায় পাল্লাটি ঠিকমতো বন্ধ হয় না।",
            },
        )
        if created:
            Event.objects.create(ticket=ticket, actor=neighbor, label="সমস্যা জানানো হয়েছে")
            Notification.objects.create(
                ticket=ticket, recipient=manager, text=ticket.title
            )
            for label, uploader, repaired in [
                ("Before", neighbor, False),
                ("After", tech, True),
            ]:
                attachment = Attachment(ticket=ticket, uploader=uploader, label=label)
                save_file(attachment.image, "panel.jpg", panel_diagram(repaired))
                attachment.save()
            transition(
                manager,
                ticket.pk,
                "assign",
                {
                    "assignee": tech,
                    "priority": "normal",
                    "due_at": now + timedelta(days=2),
                },
            )
            transition(tech, ticket.pk, "start", {})
            transition(
                tech,
                ticket.pk,
                "resolve",
                {
                    "note": "পাল্লা বদলে কবজা ঠিক করা হয়েছে। সংযুক্ত চিত্রে আগের ও পরের অবস্থা দেখুন।"
                },
            )

    def publish_resident_notices(self):
        manager = User.objects.get(username="mirpur-manager")
        now = timezone.now()
        months = "জানুয়ারি ফেব্রুয়ারি মার্চ এপ্রিল মে জুন জুলাই আগস্ট সেপ্টেম্বর অক্টোবর নভেম্বর ডিসেম্বর".split()
        digits = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
        notices = [
            (
                BUILDINGS[0],
                "পানির ট্যাংক পরিষ্কার ও সরবরাহে সাময়িক বিরতি",
                2,
                "সকাল ৯টা থেকে দুপুর ১২টা",
                "ছাদের ট্যাংক ও ভবনের সব ফ্ল্যাট",
                "নিয়মিত পরিচ্ছন্নতার অংশ হিসেবে ছাদের ট্যাংক পরিষ্কার করা হবে। এই সময়ে ফ্ল্যাটে পানি সরবরাহ বন্ধ থাকবে।",
                "সকাল ৯টার আগে পরিবারের প্রয়োজনমতো পানি সংরক্ষণ করুন।",
                "দুপুর ১২টার পরও পানি না এলে পোর্টালে ফ্ল্যাট নম্বর উল্লেখ করে প্লাম্বিং টিকিট খুলুন।",
                True,
            ),
            (
                BUILDINGS[1],
                "লিফট সার্ভিসিং ও যাতায়াতের বিকল্প ব্যবস্থা",
                3,
                "সকাল ১০টা থেকে বেলা সাড়ে ১১টা",
                "প্রধান লিফট ও নিচতলার লবি",
                "দরজার সেন্সর ও লেভেলিং ব্যবস্থা পরীক্ষার জন্য প্রধান লিফট সাময়িকভাবে বন্ধ থাকবে।",
                "নির্ধারিত সময়ে সিঁড়ি ব্যবহার করুন এবং সিঁড়ির প্রবেশপথ খালি রাখুন।",
                "সিঁড়ি ব্যবহারে সহায়তা প্রয়োজন হলে আগের দিন সন্ধ্যার মধ্যে ব্যবস্থাপককে মেসেজ করুন।",
                True,
            ),
            (
                BUILDINGS[2],
                "পার্কিংয়ের দাগ নবায়ন ও অস্থায়ী পার্কিং",
                4,
                "সকাল ৮টা থেকে দুপুর ১টা",
                "নিচতলার পার্কিং এলাকা",
                "গাড়ি ও পথচারীর চলাচলের পথ স্পষ্ট করতে পার্কিংয়ের দাগ নতুন করে রং করা হবে।",
                "সকাল ৮টার আগে গাড়ি সরিয়ে নিন। অস্থায়ী পার্কিংয়ের স্থান কেয়ারটেকারের কাছে জেনে নিন।",
                "রং শুকানোর পর প্রবেশপথ খুলে দেওয়া হবে। ততক্ষণ প্রবেশপথে গাড়ি রাখবেন না।",
                False,
            ),
            (
                None,
                "বাসিন্দা সভা ও রক্ষণাবেক্ষণ প্রস্তাব গ্রহণ",
                6,
                "বিকেল ৫টা থেকে সন্ধ্যা ৬টা",
                "শিউলি নিবাসের নিচতলার লবি",
                "মিরপুর ইস্টার্ন হাউজিংয়ের ভবনগুলোর সাধারণ স্থান পরিষ্কার, আলো ও পানি সরবরাহ নিয়ে বাসিন্দাদের মতামত নেওয়া হবে।",
                "আলোচ্যসূচিতে বিষয় যুক্ত করতে সভার আগের দিন সন্ধ্যা ৬টার মধ্যে ভবন ও ফ্ল্যাট নম্বরসহ ব্যবস্থাপককে মেসেজ করুন।",
                "সভায় প্রতিটি পরিবারের একজন প্রতিনিধি অংশ নিতে পারবেন। উপস্থিত হতে না পারলেও লিখিত প্রস্তাব পাঠানো যাবে।",
                False,
            ),
        ]
        for (
            building_name,
            title,
            days,
            hours,
            place,
            reason,
            first,
            second,
            ack,
        ) in notices:
            buildings = (
                manager.buildings.filter(name=building_name)
                if building_name
                else manager.buildings.all()
            )
            scope = building_name or "মিরপুর ইস্টার্ন হাউজিং"
            day = timezone.localdate(now) + timedelta(days=days)
            date = f"{day.day} {months[day.month - 1]} {day.year}".translate(digits)
            notice, created = Announcement.objects.get_or_create(
                author=manager,
                title=title,
                defaults={
                    "issuing_office": f"{scope} · ভবন ব্যবস্থাপনা দপ্তর",
                    "addressee": f"{scope} এলাকার সকল বাসিন্দা"
                    if not building_name
                    else f"{scope} ভবনের সকল বাসিন্দা",
                    "signed_by": str(manager),
                    "contact": f"FixNest → Messages → {manager} (mirpur-manager)",
                    "publish_at": now,
                    "expires_at": now + timedelta(days=days + 1),
                    "requires_ack": ack,
                    "message": (
                        f"<p>সম্মানিত বাসিন্দাবৃন্দ,</p><p>{reason}</p>"
                        f"<p><strong>তারিখ ও সময়</strong><br>{date}, {hours} (ঢাকা সময়)</p>"
                        f"<p><strong>স্থান</strong><br>{place}</p>"
                        f"<h4>বাসিন্দাদের করণীয়</h4><ol><li>{first}</li><li>{second}</li></ol>"
                        "<p>আপনাদের সহযোগিতার জন্য ধন্যবাদ।</p>"
                    ),
                },
            )
            if created:
                residents = User.objects.filter(
                    is_active=True, role=User.Role.RESIDENT, buildings__in=buildings
                ).distinct()
                notice.recipients.set(
                    [manager.pk, *residents.values_list("pk", flat=True)]
                )
