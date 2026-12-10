from django.core.management.base import BaseCommand
from django.db import transaction

from portal.models import SiteText
from portal.site_text import defaults


class Command(BaseCommand):
    help = "Add new website text and refresh defaults while preserving published overrides."

    @transaction.atomic
    def handle(self, *args, **options):
        saved = {(row.section, row.key): row for row in SiteText.objects.all()}
        new, changed = [], []
        for section, entries in defaults().items():
            for key, original in entries.items():
                row = saved.get((section, key))
                if row is None:
                    new.append(SiteText(section=section, key=key, original=original))
                elif row.original != original:
                    row.original = original
                    changed.append(row)
        SiteText.objects.bulk_create(new, ignore_conflicts=True)
        SiteText.objects.bulk_update(changed, ["original"])
        self.stdout.write(
            f"Added {len(new)} entries and refreshed {len(changed)} defaults."
        )
