import json
from pathlib import Path
from django.db import migrations


def add_editor_labels(apps, schema_editor):
    model = apps.get_model("portal", "SiteText")
    catalog = Path(__file__).resolve().parents[1] / "site_copy.json"
    labels = json.loads(catalog.read_text(encoding="utf-8"))["text_editor"]
    model.objects.using(schema_editor.connection.alias).bulk_create(
        [
            model(section="text_editor", key=key, original=value)
            for key, value in labels.items()
        ],
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = [("portal", "0009_editable_website_text")]
    operations = [migrations.RunPython(add_editor_labels, migrations.RunPython.noop)]
