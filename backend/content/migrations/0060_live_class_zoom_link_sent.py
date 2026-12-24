from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def record_links_already_sent(apps, schema_editor):
    """Students with a confirmation email already have the current link, so nobody is emailed again."""
    booking = apps.get_model("content", "LiveClassBooking")
    slot = apps.get_model("content", "TutorAvailabilitySlot")
    booking.objects.filter(confirmation_sent_at__isnull=False).update(
        zoom_link_sent=Subquery(slot.objects.filter(pk=OuterRef("slot_id")).values("zoom_join_url")[:1])
    )


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0059_tutor_monthly_reports"),
    ]

    operations = [
        migrations.AddField(
            model_name="liveclassbooking",
            name="zoom_link_sent",
            field=models.URLField(blank=True, db_default="", default="", editable=False),
        ),
        migrations.RunPython(record_links_already_sent, migrations.RunPython.noop),
    ]
