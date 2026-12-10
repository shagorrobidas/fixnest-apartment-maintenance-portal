from functools import partial
from uuid import uuid4
from django.utils.timezone import now
from django.contrib.auth.models import AbstractUser
from django.db import models, transaction
from django.dispatch import receiver
from django.db.models import F, Q


class User(AbstractUser):
    class Role(models.TextChoices):
        RESIDENT = "resident", "Resident"
        MANAGER = "manager", "Manager"
        TECH = "technician", "Technician"

    role = models.CharField(max_length=12, choices=Role.choices, default=Role.RESIDENT)
    email = models.EmailField(unique=True)
    must_change_password = models.BooleanField(default=False)
    specialty = models.CharField(max_length=100, blank=True)
    buildings = models.ManyToManyField("Building", blank=True, related_name="staff")

    def __str__(self):
        return self.get_full_name() or self.username


class NoticeTemplate(models.Model):
    title = models.CharField(max_length=150)
    message = models.TextField(max_length=3000)

    def __str__(self):
        return self.title


class NoticeDraft(models.Model):
    author = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="notice_drafts"
    )
    data = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]


class AnnouncementQuerySet(models.QuerySet):
    def active_at(self, now):
        return self.filter(publish_at__lte=now).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now)
        )


class Announcement(models.Model):
    objects = AnnouncementQuerySet.as_manager()
    publish_at = models.DateTimeField(default=now, db_index=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    requires_ack = models.BooleanField(default=False)
    acknowledged_by = models.ManyToManyField(User, related_name="+", blank=True)

    issuing_office = models.CharField(max_length=150, blank=True)
    addressee = models.CharField(max_length=500, blank=True)
    contact = models.CharField(max_length=200, blank=True)
    signed_by = models.CharField(max_length=310, blank=True)
    author = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="posted_announcements"
    )
    recipients = models.ManyToManyField(User, related_name="dashboard_announcements")
    title = models.CharField(max_length=150)
    message = models.TextField(max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-publish_at", "-pk"]


class Building(models.Model):
    name = models.CharField(max_length=80, unique=True)

    def __str__(self):
        return self.name


class BuildingLocation(models.Model):
    building = models.ForeignKey(
        Building, on_delete=models.CASCADE, related_name="locations"
    )
    block = models.CharField(max_length=60, blank=True)
    floor = models.SmallIntegerField()

    class Meta:
        ordering = ["building__name", "block", "floor"]
        constraints = [
            models.UniqueConstraint(
                fields=["building", "block", "floor"],
                name="unique_building_block_floor",
            )
        ]

    def __str__(self):
        return " / ".join(
            filter(None, (str(self.building), self.block, str(self.floor)))
        )

    @transaction.atomic
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.units.update(
            building_id=self.building_id, block=self.block, floor=self.floor
        )


class ContactEnquiry(models.Model):
    name = models.CharField(max_length=120)
    email = models.EmailField()
    message = models.TextField(max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name_plural = "contact enquiries"

    def __str__(self):
        return self.name


def profile_upload_path(instance, filename):
    return f"profiles/{instance.user_id}/{uuid4().hex}.jpg"


class PersonProfile(models.Model):
    class Document(models.TextChoices):
        NID = "nid", "National ID (NID)"
        BIRTH = "birth", "Birth certificate"

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="person_profile"
    )
    phone = models.CharField(max_length=32)
    emergency_name = models.CharField(max_length=120)
    emergency_phone = models.CharField(max_length=32)
    present_address = models.CharField(max_length=500, blank=True)
    permanent_address = models.CharField(max_length=500, blank=True)
    household_size = models.PositiveSmallIntegerField(null=True, blank=True)
    experience_years = models.PositiveSmallIntegerField(null=True, blank=True)
    document_type = models.CharField(max_length=8, choices=Document.choices, blank=True)
    document_number = models.CharField(max_length=40, blank=True)
    document_photo = models.ImageField(upload_to=profile_upload_path, blank=True)
    portrait = models.ImageField(upload_to=profile_upload_path, blank=True)


class DocumentRequest(models.Model):
    class Item(models.TextChoices):
        ID_PHOTO = "document_photo", "Identity document photo"
        ID_NUMBER = "document_number", "Identity document number"
        PORTRAIT = "portrait", "Profile photo"

    person = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="document_requests"
    )
    requested_by = models.ForeignKey(
        User, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    item = models.CharField(max_length=20, choices=Item.choices)
    note = models.CharField(max_length=400, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["person", "item"],
                condition=Q(submitted_at__isnull=True),
                name="one_pending_profile_item",
            ),
        ]


class Unit(models.Model):
    location = models.ForeignKey(
        BuildingLocation, on_delete=models.PROTECT, editable=False, related_name="units"
    )
    building = models.ForeignKey(Building, on_delete=models.PROTECT)
    number = models.CharField(max_length=20)
    block = models.CharField(max_length=60, blank=True)
    floor = models.SmallIntegerField(default=0)
    active = models.BooleanField(default=True)

    @transaction.atomic
    def save(self, *args, **kwargs):
        fields = kwargs.get("update_fields")
        coordinates = {
            "building_id": self.building_id,
            "block": self.block,
            "floor": self.floor,
        }
        if fields is None or set(fields).intersection({"building", *coordinates}):
            if fields is not None:
                unchanged = set(coordinates) - set(fields)
                if "building" in fields:
                    unchanged.discard("building_id")
                if unchanged:
                    coordinates.update(
                        Unit.objects.filter(pk=self.pk).values(*unchanged).get()
                    )
                kwargs["update_fields"] = set(fields) | {"location"}
            self.location, _ = (
                BuildingLocation.objects.select_for_update().get_or_create(
                    **coordinates
                )
            )
        super().save(*args, **kwargs)
        if not self.active and (
            kwargs.get("update_fields") is None or "active" in kwargs["update_fields"]
        ):
            self.rental_listings.filter(published=True).update(
                published=False, version=F("version") + 1
            )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["building", "number"], name="unique_unit_number"
            )
        ]
        ordering = ["building__name", "floor", "number"]

    def __str__(self):
        return f"{self.building} / {self.number}"


class Occupancy(models.Model):
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="occupancies")
    resident = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="occupancies"
    )
    starts = models.DateField()
    ends = models.DateField(blank=True, null=True)

    class Meta:
        indexes = [models.Index(fields=["unit", "starts", "ends"])]
        constraints = [
            models.UniqueConstraint(
                fields=["resident"],
                condition=Q(ends__isnull=True),
                name="one_open_occupancy_per_resident",
            ),
            models.CheckConstraint(
                condition=Q(ends__isnull=True) | Q(ends__gte=F("starts")),
                name="valid_occupancy_dates",
            ),
        ]


class Category(models.Model):
    name = models.CharField(max_length=60, unique=True)
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class MaintenanceIncident(models.Model):
    class Status(models.TextChoices):
        ASSIGNED = "assigned", "দায়িত্ব দেওয়া হয়েছে"
        WORK = "in_progress", "কাজ চলছে"
        RESOLVED = "resolved", "সমাধান হয়েছে"

    building = models.ForeignKey(Building, on_delete=models.PROTECT)
    title = models.CharField(max_length=120)
    assignee = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="maintenance_incidents"
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.ASSIGNED
    )
    revision = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]


class IncidentUpdate(models.Model):
    incident = models.ForeignKey(
        MaintenanceIncident, on_delete=models.CASCADE, related_name="updates"
    )
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    label = models.CharField(max_length=80)
    note = models.TextField(blank=True, max_length=1500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]


class Ticket(models.Model):
    incident = models.ForeignKey(
        MaintenanceIncident,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="tickets",
    )

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        ASSIGNED = "assigned", "Assigned"
        WORK = "in_progress", "In progress"
        RESOLVED = "resolved", "Resolved"
        CLOSED = "closed", "Closed"
        REOPENED = "reopened", "Reopened"
        CANCELLED = "cancelled", "Cancelled"

    class Priority(models.TextChoices):
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    reporter = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="reported"
    )
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT)
    category = models.ForeignKey(Category, on_delete=models.PROTECT)
    assignee = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="assigned"
    )
    title = models.CharField(max_length=120)
    description = models.TextField(max_length=3000)
    description_html = models.TextField(blank=True, editable=False)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.SUBMITTED
    )
    priority = models.CharField(
        max_length=8, choices=Priority.choices, default=Priority.NORMAL
    )
    due_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(blank=True, null=True)
    needs_info = models.BooleanField(default=False)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        indexes = [
            models.Index(fields=["status", "due_at"]),
            models.Index(fields=["assignee", "status"]),
            models.Index(fields=["reporter", "status"]),
        ]

    @property
    def reference(self):
        return f"FN-{self.pk:05d}"

    def __str__(self):
        return f"{self.reference} {self.title}"


class Event(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    label = models.CharField(max_length=80)
    note = models.TextField(max_length=1500, blank=True)
    from_status = models.CharField(max_length=16, blank=True)
    to_status = models.CharField(max_length=16, blank=True)
    internal = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]


def upload_path(instance, filename):
    return f"tickets/{instance.ticket_id}/{uuid4().hex}.jpg"


class Attachment(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="photos")
    uploader = models.ForeignKey(User, on_delete=models.PROTECT)
    image = models.ImageField(upload_to=upload_path)
    label = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)


class Notification(models.Model):
    recipient = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="notices"
    )
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT)
    text = models.CharField(max_length=120)
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]


class DirectMessage(models.Model):
    sender = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="sent_messages"
    )
    recipient = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="received_messages"
    )
    body = models.CharField(max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)
    read = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["sender", "recipient", "-created_at"]),
            models.Index(fields=["recipient", "read"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(sender=F("recipient")),
                name="different_message_participants",
            ),
        ]


@receiver(models.signals.post_delete, sender=PersonProfile)
def delete_profile_images(sender, instance, **kwargs):
    for image in (instance.portrait, instance.document_photo):
        if image:
            transaction.on_commit(
                partial(image.storage.delete, image.name), using=kwargs["using"]
            )


def rental_media_path(instance, filename):
    return f"rentals/{instance.unit_id}/{uuid4().hex}.{filename.rsplit('.', 1)[-1]}"


class RentalListing(models.Model):
    unit = models.ForeignKey(
        Unit, on_delete=models.PROTECT, related_name="rental_listings"
    )
    posted_by = models.ForeignKey(User, on_delete=models.PROTECT)
    published = models.BooleanField(default=True)
    draft = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)
    title = models.CharField(max_length=120)
    address = models.CharField(max_length=240)
    description = models.TextField(max_length=4000)
    bedrooms = models.PositiveSmallIntegerField(null=True)
    bathrooms = models.PositiveSmallIntegerField(null=True)
    area_sqft = models.PositiveIntegerField(null=True)
    available_from = models.DateField(null=True)
    monthly_rent = models.PositiveIntegerField(null=True)
    service_charge = models.PositiveIntegerField(default=0)
    deposit = models.PositiveIntegerField(default=0)
    amenities = models.TextField(max_length=1500, blank=True)
    conditions = models.TextField(max_length=2000)
    contact_name = models.CharField(max_length=120)
    contact_phone = models.CharField(max_length=32)
    viewing_hours = models.CharField(max_length=180, blank=True)
    cover = models.ImageField(upload_to=rental_media_path, blank=True)
    video = models.FileField(upload_to=rental_media_path, blank=True)
    faqs = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def viewing_phone_uri(self):
        digits = "".join(c for c in self.contact_phone if c.isdecimal())
        if not digits or all(int(c) == 0 for c in digits):
            return ""
        return "tel:" + ("+" if self.contact_phone.startswith("+") else "") + digits

    @property
    def monthly_total(self):
        if self.monthly_rent is not None:
            return self.monthly_rent + self.service_charge
        return None

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["unit"],
                condition=Q(published=True),
                name="one_published_rental_per_unit",
            )
        ]


@receiver(models.signals.post_delete, sender=RentalListing)
def delete_rental_media(sender, instance, using, **kwargs):
    for media in (instance.cover, instance.video):
        if media:
            transaction.on_commit(
                partial(media.storage.delete, media.name), using=using
            )


class RentalPhoto(models.Model):
    listing = models.ForeignKey(
        RentalListing, related_name="gallery", on_delete=models.CASCADE
    )
    image = models.ImageField(upload_to="rentals/gallery/%Y/%m/")

    class Meta:
        ordering = ["pk"]


@receiver(models.signals.post_delete, sender=RentalPhoto)
def delete_gallery_file(sender, instance, using, **kwargs):
    transaction.on_commit(
        partial(instance.image.storage.delete, instance.image.name), using=using
    )


class ViewingRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        DECLINED = "declined", "Declined"

    listing = models.ForeignKey(
        RentalListing, related_name="viewings", on_delete=models.CASCADE
    )
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=32)
    preferred_at = models.DateTimeField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["listing", "phone", "preferred_at"],
                name="unique_viewing_request",
            )
        ]


class SiteText(models.Model):
    section = models.CharField(max_length=80)
    key = models.CharField(max_length=100)
    original = models.TextField(verbose_name="Default text")
    replacement = models.TextField(
        blank=True, help_text="Leave empty to use the default text."
    )

    class Meta:
        ordering = ["section", "key"]
        constraints = [
            models.UniqueConstraint(fields=["section", "key"], name="unique_site_text")
        ]
        verbose_name_plural = "Website text"
        verbose_name = "Website text"

    def __str__(self):
        return self.original
