from django.db import migrations
from django.utils.html import linebreaks


def preserve_plain_text(apps, schema_editor):
    notices = apps.get_model("portal", "Announcement").objects.using(
        schema_editor.connection.alias
    )
    for notice in notices.only("pk", "message").iterator():
        notices.filter(pk=notice.pk).update(
            message=linebreaks(notice.message, autoescape=True)
        )


class Migration(migrations.Migration):
    dependencies = [("portal", "0011_user_must_change_password_announcement")]
    operations = [migrations.RunPython(preserve_plain_text, migrations.RunPython.noop)]
