import secrets
from contextlib import ExitStack
from datetime import timedelta
from io import BytesIO, StringIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from portal.incidents import record_update
from portal.models import (
    Announcement,
    Category,
    ContactEnquiry,
    DirectMessage,
    DocumentRequest,
    Event,
    MaintenanceIncident,
    NoticeDraft,
    NoticeTemplate,
    Notification,
    Occupancy,
    PersonProfile,
    RentalListing,
    RentalPhoto,
    Ticket,
    Unit,
    User,
    ViewingRequest,
)
from portal.services import current_occupancies, transition


DEMO_PHONE = "00000000000"


class Command(BaseCommand):
    help = "Add fictional Dhaka apartment operations and rentals for a local university presentation."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Demo seeding is prohibited in production mode.")

        output = StringIO()
        call_command("seed_full_demo", stdout=output)
        self.stdout.write(output.getvalue())

        credentials = []
        now = timezone.now()
        today = timezone.localdate(now)
        with ExitStack() as files:
            with transaction.atomic():
                accounts = User.objects.in_bulk(
                    [
                        "demo-manager",
                        "demo-resident",
                        "demo-resident-2",
                        "demo-resident-3",
                        "demo-tech",
                    ],
                    field_name="username",
                )
                manager = User.objects.select_for_update().get(
                    pk=accounts["demo-manager"].pk
                )
                resident = accounts["demo-resident"]
                neighbor = accounts["demo-resident-2"]
                maple_resident = accounts["demo-resident-3"]
                technician = accounts["demo-tech"]
                cedar = manager.buildings.get(name="Cedar Court")
                maple = manager.buildings.get(name="Maple Heights")
                flats = self.units(cedar, maple)

                farzana = self.person(
                    "farzana",
                    "Farzana Noor",
                    maple,
                    credentials,
                    today,
                    unit=flats["C-202"],
                )
                imran = self.person(
                    "imran",
                    "Imran Kabir",
                    cedar,
                    credentials,
                    today,
                    unit=flats["A-202"],
                )
                nabila = self.person(
                    "nabila",
                    "Nabila Rahman",
                    cedar,
                    credentials,
                    today,
                    unit=flats["B-401"],
                )
                tariq = self.person(
                    "tariq",
                    "Tariq Alam",
                    maple,
                    credentials,
                    today,
                    unit=flats["D-301"],
                )
                electrician = self.person(
                    "jamil",
                    "Jamil Uddin",
                    cedar,
                    credentials,
                    today,
                    specialty="Electrical",
                )
                plumber = self.person(
                    "shuvo",
                    "Shuvo Das",
                    maple,
                    credentials,
                    today,
                    specialty="Plumbing",
                )

                for person in (
                    *accounts.values(),
                    farzana,
                    imran,
                    nabila,
                    tariq,
                    electrician,
                    plumber,
                ):
                    self.profile(person, files)
                self.document_requests(manager, resident, neighbor, now)

                if not Occupancy.objects.filter(
                    resident=nabila, unit=flats["A-201"], ends__isnull=False
                ).exists():
                    Occupancy.objects.create(
                        resident=nabila,
                        unit=flats["A-201"],
                        starts=today - timedelta(days=220),
                        ends=today - timedelta(days=95),
                    )
                water, _ = Category.objects.get_or_create(name="Water supply")
                electrical = Category.objects.get(name="Electrical")
                lift, _ = Category.objects.get_or_create(name="Lift and access")
                self.incident(
                    manager,
                    technician,
                    cedar,
                    water,
                    "Cedar Court overhead tank supply failure",
                    [
                        (
                            resident,
                            "No water in the kitchen after morning pump cycle",
                            "There was no water from the kitchen or bathroom taps after 7:30 am.",
                        ),
                        (
                            neighbor,
                            "Low water pressure at ground level",
                            "Water stopped during the morning refill. The caretaker confirmed the pump was running.",
                        ),
                        (
                            imran,
                            "Bathroom taps stopped running in A-202",
                            "Both taps stopped shortly after the supply switched to the overhead tank.",
                        ),
                    ],
                    now,
                )
                self.incident(
                    manager,
                    plumber,
                    maple,
                    water,
                    "Maple Heights ground-floor service valve",
                    [
                        (
                            maple_resident,
                            "Intermittent water supply in C-201",
                            "Pressure returned for five minutes and then dropped again.",
                        ),
                        (
                            farzana,
                            "Water supply weak in C-202",
                            "The kitchen tap runs at a trickle when the building supply is on.",
                        ),
                    ],
                    now - timedelta(days=3),
                    resolved=True,
                )
                self.individual_tickets(
                    manager,
                    electrician,
                    plumber,
                    nabila,
                    tariq,
                    electrical,
                    lift,
                    water,
                    now,
                )
                self.communications(
                    manager,
                    resident,
                    neighbor,
                    technician,
                    maple_resident,
                    farzana,
                    cedar,
                    maple,
                    now,
                )
                self.rentals(manager, flats, now, today, files)
            files.pop_all()

        for username, password in credentials:
            self.stdout.write(f"{username}: {password}")
        self.stdout.write(
            self.style.SUCCESS(
                "University demo ready. Existing demo passwords were preserved."
            )
        )

    def units(self, cedar, maple):
        inventory = [
            (cedar, "A", 2, "A-201", True),
            (cedar, "A", 2, "A-202", True),
            (cedar, "B", 4, "B-401", True),
            (cedar, "B", 4, "B-402", True),
            (cedar, "B", 5, "B-501", True),
            (maple, "C", 2, "C-202", True),
            (maple, "C", 3, "C-301", True),
            (maple, "D", 3, "D-301", True),
            (maple, "D", 4, "D-401", True),
            (maple, "D", 4, "D-402", False),
        ]
        flats = {}
        for building, block, floor, number, active in inventory:
            flats[number], _ = Unit.objects.get_or_create(
                building=building,
                number=number,
                defaults={"block": block, "floor": floor, "active": active},
            )
        return flats

    def person(
        self, key, name, building, credentials, today, *, unit=None, specialty=""
    ):
        username = f"demo-campus-{key}"
        person = User.objects.filter(username=username).first()
        if person is None:
            password = secrets.token_urlsafe(15)
            person = User.objects.create_user(
                username=username,
                email=f"{username}@example.test",
                password=password,
                first_name=name,
                role=User.Role.TECH if specialty else User.Role.RESIDENT,
                specialty=specialty,
            )
            person.buildings.add(building)
            if unit:
                Occupancy.objects.create(
                    resident=person, unit=unit, starts=today - timedelta(days=95)
                )
            credentials.append((username, password))
        return person

    def profile(self, person, files):
        address = (
            "Mirpur, Dhaka"
            if person.buildings.filter(name="Cedar Court").exists()
            else "Uttara, Dhaka"
        )
        profile, created = PersonProfile.objects.get_or_create(
            user=person,
            defaults={
                "phone": DEMO_PHONE,
                "emergency_name": "Demo household contact",
                "emergency_phone": DEMO_PHONE,
                "present_address": address,
                "permanent_address": address,
                "household_size": 3 if person.role == User.Role.RESIDENT else None,
                "experience_years": 5 if person.role == User.Role.TECH else None,
            },
        )
        if created and person.username == "demo-resident-2":
            profile.document_type = PersonProfile.Document.NID
            profile.document_number = "DEMO-ID-002"
            self.save_image(
                profile.document_photo, "demo-document.jpg", demo_document(), files
            )
            profile.save(
                update_fields=["document_type", "document_number", "document_photo"]
            )

    def document_requests(self, manager, resident, neighbor, now):
        for person, item, note, submitted_at in [
            (
                resident,
                DocumentRequest.Item.PORTRAIT,
                "Please add a demo profile photo before the handover.",
                None,
            ),
            (
                neighbor,
                DocumentRequest.Item.ID_PHOTO,
                "Fictional handover document for the demo.",
                now - timedelta(days=2),
            ),
        ]:
            if not person.document_requests.filter(item=item).exists():
                DocumentRequest.objects.create(
                    person=person,
                    requested_by=manager,
                    item=item,
                    note=note,
                    submitted_at=submitted_at,
                )

    def report(self, reporter, title, description, category, manager, submitted_at):
        ticket = Ticket.objects.filter(reporter=reporter, title=title).first()
        if ticket:
            return ticket, False
        occupancy = current_occupancies().get(resident=reporter)
        ticket = Ticket.objects.create(
            reporter=reporter,
            unit=occupancy.unit,
            category=category,
            title=title,
            description=description,
            priority=Ticket.Priority.HIGH,
        )
        Ticket.objects.filter(pk=ticket.pk).update(created_at=submitted_at)
        event = Event.objects.create(
            ticket=ticket, actor=reporter, label="Request submitted"
        )
        Event.objects.filter(pk=event.pk).update(created_at=submitted_at)
        Notification.objects.create(
            recipient=manager, ticket=ticket, text="New maintenance request"
        )
        return ticket, True

    def incident(
        self,
        manager,
        technician,
        building,
        category,
        title,
        reports,
        started_at,
        *,
        resolved=False,
    ):
        incident, created = MaintenanceIncident.objects.get_or_create(
            building=building,
            title=title,
            defaults={"assignee": technician},
        )
        if not created:
            return
        tickets = [
            self.report(
                person,
                subject,
                detail,
                category,
                manager,
                started_at - timedelta(days=1),
            )[0]
            for person, subject, detail in reports
        ]
        record_update(
            incident,
            tickets,
            manager,
            "Related water supply reports grouped",
            link=True,
            notify_tech=True,
        )
        incident.status = MaintenanceIncident.Status.WORK
        incident.revision += 1
        incident.save()
        record_update(
            incident,
            tickets,
            technician,
            "Pump and supply line inspection started",
            "Pressure readings recorded on each affected floor.",
        )
        if resolved:
            incident.status = MaintenanceIncident.Status.RESOLVED
            incident.revision += 1
            incident.save()
            record_update(
                incident,
                tickets,
                technician,
                "Service valve replaced",
                "Supply restored and pressure checked on both affected floors.",
            )
            transition(tickets[0].reporter, tickets[0].pk, "close", {})

    def individual_tickets(
        self, manager, electrician, plumber, nabila, tariq, electrical, lift, water, now
    ):
        for person, category, title, detail in [
            (
                nabila,
                electrical,
                "Stairwell lights out between levels 3 and 4",
                "The motion sensor clicks but neither light turns on after dark.",
            ),
            (
                nabila,
                lift,
                "Lift display flickers at level 4",
                "The lift stops at the right floor, but the floor number intermittently disappears.",
            ),
            (
                tariq,
                water,
                "Water collecting beneath the kitchen supply valve",
                "A dry towel becomes damp within ten minutes when the supply valve is open.",
            ),
        ]:
            ticket, created = self.report(
                person, title, detail, category, manager, now - timedelta(days=4)
            )
            if not created:
                continue
            if category == electrical:
                transition(
                    manager,
                    ticket.pk,
                    "assign",
                    {
                        "assignee": electrician,
                        "priority": Ticket.Priority.URGENT,
                        "due_at": now - timedelta(days=1),
                    },
                )
                transition(electrician, ticket.pk, "start", {})
            elif category == water:
                transition(
                    manager,
                    ticket.pk,
                    "assign",
                    {
                        "assignee": plumber,
                        "priority": Ticket.Priority.HIGH,
                        "due_at": now + timedelta(days=2),
                    },
                )
                transition(
                    manager,
                    ticket.pk,
                    "ask",
                    {"note": "Does the leak stop when you close the supply valve?"},
                )

    def communications(
        self,
        manager,
        resident,
        neighbor,
        technician,
        maple_resident,
        farzana,
        cedar,
        maple,
        now,
    ):
        notices = [
            (
                cedar,
                "পানির পাম্প পরিদর্শন চলছে",
                "<p>সকালের পানি সরবরাহের সমস্যাটি পরীক্ষা করা হচ্ছে। "
                "পানি ফিরে এলে জানিয়ে দিন।</p>",
                [resident, neighbor, technician],
                -1,
                30,
                True,
            ),
            (
                maple,
                "ছাদ ও পানির ট্যাংক পরিদর্শন",
                "<p>নির্ধারিত দিনে ছাদ ও ট্যাংক পরিদর্শন করা হবে। সাধারণ চলাচলের পথ খালি রাখুন।</p>",
                [maple_resident, farzana],
                2,
                9,
                False,
            ),
            (
                maple,
                "সার্ভিস ভালভ মেরামত সম্পন্ন",
                "<p>পরীক্ষার পর ভবনের পানি সরবরাহ চালু করা হয়েছে।</p>",
                [maple_resident, farzana],
                -9,
                -4,
                False,
            ),
        ]
        for building, title, message, people, start, end, acknowledgement in notices:
            notice, created = Announcement.objects.get_or_create(
                author=manager,
                title=title,
                defaults={
                    "message": message,
                    "issuing_office": building.name,
                    "addressee": f"{building.name} · ভবনের সংশ্লিষ্ট বাসিন্দা ও কর্মী",
                    "signed_by": str(manager),
                    "contact": "office@example.test",
                    "publish_at": now + timedelta(days=start),
                    "expires_at": now + timedelta(days=end),
                    "requires_ack": acknowledgement,
                },
            )
            if created:
                notice.recipients.set([manager, *people])
                if acknowledgement:
                    notice.acknowledged_by.add(neighbor)
        title = "লিফট সার্ভিসিংয়ের প্রস্তুতি"
        message = "<p>সার্ভিসিংয়ের দিন লিফটের কাছে সাময়িক নির্দেশনা টাঙানো হবে।</p>"
        NoticeDraft.objects.get_or_create(
            author=manager,
            data={
                "title": title,
                "message": message,
                "audience": "resident",
                "building": str(cedar.pk),
            },
        )
        NoticeTemplate.objects.get_or_create(
            title="ভবনের রক্ষণাবেক্ষণ নোটিশ", defaults={"message": message}
        )

        for sender, recipient, body, read in [
            (
                resident,
                manager,
                "The caretaker confirmed that the whole B block lost water this morning.",
                True,
            ),
            (
                manager,
                resident,
                "I grouped the reports and assigned the pump inspection to Rafi.",
                False,
            ),
            (
                technician,
                resident,
                "I am checking the pressure at your floor. Is the kitchen tap still dry?",
                False,
            ),
            (
                farzana,
                manager,
                "The kitchen pressure is steady after the valve replacement. Thank you.",
                False,
            ),
        ]:
            DirectMessage.objects.get_or_create(
                sender=sender, recipient=recipient, body=body, defaults={"read": read}
            )

    def rentals(self, manager, flats, now, today, files):
        inventory = [
            (
                "A-201",
                "Two-bedroom flat near Mirpur 10",
                "Mirpur 10, Dhaka",
                2,
                2,
                940,
                21500,
                2500,
                0,
                "published",
            ),
            (
                "B-402",
                "Three-bedroom family apartment in Mirpur",
                "Mirpur, Dhaka",
                3,
                2,
                1280,
                28500,
                3500,
                8,
                "published",
            ),
            (
                "C-301",
                "South-facing two-bedroom flat in Uttara",
                "Uttara Sector 11, Dhaka",
                2,
                2,
                1100,
                26000,
                3000,
                15,
                "published",
            ),
            (
                "D-401",
                "Top-floor apartment awaiting final inspection",
                "Uttara Sector 11, Dhaka",
                3,
                2,
                1370,
                32000,
                3500,
                22,
                "draft",
            ),
            (
                "D-402",
                "Archive example for withdrawn apartment",
                "Uttara Sector 11, Dhaka",
                2,
                2,
                1050,
                24000,
                3000,
                0,
                "withdrawn",
            ),
        ]
        listings = {}
        for (
            number,
            title,
            address,
            beds,
            baths,
            area,
            rent,
            service,
            days,
            status,
        ) in inventory:
            unit = flats[number]
            listing = RentalListing.objects.filter(unit=unit, title=title).first()
            if listing is None:
                vacant = (
                    unit.active and not current_occupancies().filter(unit=unit).exists()
                )
                if status in ("published", "draft") and not vacant:
                    continue
                if unit.rental_listings.filter(published=True).exists():
                    continue
                listing = RentalListing.objects.create(
                    unit=unit,
                    posted_by=manager,
                    title=title,
                    address=address,
                    bedrooms=beds,
                    bathrooms=baths,
                    area_sqft=area,
                    monthly_rent=rent,
                    service_charge=service,
                    deposit=rent,
                    available_from=today + timedelta(days=days),
                    published=status == "published",
                    draft=status == "draft",
                    description="<p>Separate living and dining areas with cross ventilation and tiled floors. "
                    "The caretaker manages building access and arranges accompanied viewings.</p>",
                    conditions="<p>One month’s rent as a security deposit. Utilities are billed separately.</p>",
                    amenities="Lift, generator backup for common areas, security desk, rooftop drying space",
                    contact_name=f"{unit.building.name} demo office",
                    contact_phone=DEMO_PHONE,
                    viewing_hours="Friday and Saturday, 4:00–6:00 pm",
                    faqs=[
                        {
                            "question": "What does the service charge cover?",
                            "answer": "Common-area cleaning, security and lift maintenance.",
                        },
                        {
                            "question": "How do I arrange a visit?",
                            "answer": "Submit a viewing request and wait for the manager to confirm.",
                        },
                    ],
                )
                if status != "withdrawn":
                    self.save_image(
                        listing.cover,
                        "floor-plan.jpg",
                        floor_plan(number, beds, area),
                        files,
                    )
                    listing.save(update_fields=["cover"])
                    photo = RentalPhoto(listing=listing)
                    self.save_image(
                        photo.image,
                        "building-features.jpg",
                        building_features(unit.building.name),
                        files,
                    )
                    photo.save()
            listings[number] = listing

        for number, name, days, status in [
            ("A-201", "Sabina Hossain", 2, ViewingRequest.Status.PENDING),
            ("A-201", "Fahim Islam", 3, ViewingRequest.Status.CONFIRMED),
            ("B-402", "Maliha Karim", 4, ViewingRequest.Status.PENDING),
            ("C-301", "Rashed Ali", 5, ViewingRequest.Status.DECLINED),
            ("C-301", "Tasnim Sultana", 6, ViewingRequest.Status.CONFIRMED),
        ]:
            if number in listings:
                ViewingRequest.objects.get_or_create(
                    listing=listings[number],
                    name=name,
                    phone=DEMO_PHONE,
                    defaults={
                        "preferred_at": timezone.localtime(
                            now + timedelta(days=days)
                        ).replace(
                            hour=16,
                            minute=30,
                            second=0,
                            microsecond=0,
                        ),
                        "status": status,
                    },
                )
        for name, email, message in [
            (
                "Sadia Khan",
                "demo-enquiry-1@example.test",
                "Is generator backup included in the service charge?",
            ),
            (
                "Muntasir Ahmed",
                "demo-enquiry-2@example.test",
                "Can I see only units available within two weeks?",
            ),
        ]:
            ContactEnquiry.objects.get_or_create(
                email=email, defaults={"name": name, "message": message}
            )

    def save_image(self, field, name, content, files):
        field.save(name, content, save=False)
        files.callback(field.storage.delete, field.name)


def jpeg(image):
    data = BytesIO()
    image.save(data, "JPEG", quality=88)
    return ContentFile(data.getvalue())


def floor_plan(number, bedrooms, area):
    image = Image.new("RGB", (800, 520), "#f6f3eb")
    draw = ImageDraw.Draw(image)
    draw.text((38, 30), f"FIXNEST / UNIT {number}", font_size=30, fill="#173e39")
    draw.text(
        (38, 74),
        f"Illustrative floor plan  |  {bedrooms} bedrooms  |  {area} sq ft",
        font_size=18,
        fill="#465451",
    )
    rooms = [
        ("Living / dining", 38, 128, 382, 330),
        ("Bedroom 1", 382, 128, 760, 290),
        ("Kitchen", 38, 330, 245, 470),
        ("Baths", 245, 330, 382, 470),
    ]
    if bedrooms == 3:
        rooms.extend(
            [("Bedroom 2", 382, 290, 570, 470), ("Bedroom 3", 570, 290, 760, 470)]
        )
    else:
        rooms.append(("Bedroom 2", 382, 290, 760, 470))
    for label, left, top, right, bottom in rooms:
        draw.rectangle(
            (left, top, right, bottom), fill="#e3ece6", outline="#2a5650", width=3
        )
        draw.text((left + 16, top + 16), label, font_size=20, fill="#173e39")
    return jpeg(image)


def building_features(building):
    image = Image.new("RGB", (800, 520), "#e3ece6")
    draw = ImageDraw.Draw(image)
    draw.text((38, 44), building, font_size=38, fill="#173e39")
    draw.text((38, 104), "COMMON AREAS / DEMO REFERENCE", font_size=20, fill="#465451")
    for index, label in enumerate(
        (
            "Lift and stair access",
            "Caretaker and security desk",
            "Backup power for common areas",
            "Rooftop clothes-drying area",
        )
    ):
        top = 165 + index * 72
        draw.rounded_rectangle((38, top, 760, top + 54), radius=10, fill="#f6f3eb")
        draw.text((64, top + 13), label, font_size=24, fill="#173e39")
    return jpeg(image)


def demo_document():
    image = Image.new("RGB", (700, 430), "#f6f3eb")
    draw = ImageDraw.Draw(image)
    draw.rectangle((28, 28, 672, 402), outline="#2a5650", width=5)
    draw.text((62, 78), "FIXNEST DEMO DOCUMENT", font_size=36, fill="#173e39")
    draw.text((62, 161), "Fictional profile attachment", font_size=27, fill="#173e39")
    draw.text((62, 216), "Reference: DEMO-ID-002", font_size=24, fill="#465451")
    draw.text((62, 325), "PRESENTATION SAMPLE", font_size=30, fill="#6b4e36")
    return jpeg(image)
