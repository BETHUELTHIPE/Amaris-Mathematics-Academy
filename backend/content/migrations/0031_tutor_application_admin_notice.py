from django.db import migrations, models
from django.db.models.functions import Now
from django.utils import timezone


class Migration(migrations.Migration):
    dependencies = [("content", "0030_tutor_personnel_forms")]
    operations = [
        migrations.AddField(
            model_name="tutorapplication", name="admin_notice_sent_at",
            field=models.DateTimeField(null=True, blank=True, editable=False),
        ),
        migrations.AddField(
            model_name="tutorapplication", name="admin_notice_attempts",
            field=models.PositiveIntegerField(default=0, db_default=0, editable=False),
        ),
        # Add the nullable column before setting its default to leave historical rows unscheduled.
        migrations.AddField(
            model_name="tutorapplication", name="admin_notice_next_attempt_at",
            field=models.DateTimeField(null=True, blank=True, editable=False, db_index=True),
        ),
        migrations.AlterField(
            model_name="tutorapplication", name="admin_notice_next_attempt_at",
            field=models.DateTimeField(
                default=timezone.now, db_default=Now(), null=True, blank=True, editable=False, db_index=True,
            ),
        ),
        migrations.AddField(
            model_name="tutorapplication", name="admin_notice_error",
            field=models.CharField(max_length=120, db_default="", blank=True, editable=False),
        ),
    ]
