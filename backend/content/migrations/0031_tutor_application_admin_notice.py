from django.db import migrations, models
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
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        # NULL for existing records prevents sending historical applications on deployment.
        migrations.AddField(
            model_name="tutorapplication", name="admin_notice_next_attempt_at",
            field=models.DateTimeField(null=True, blank=True, editable=False, db_index=True),
        ),
        migrations.AlterField(
            model_name="tutorapplication", name="admin_notice_next_attempt_at",
            field=models.DateTimeField(default=timezone.now, null=True, blank=True, editable=False, db_index=True),
        ),
        migrations.AddField(
            model_name="tutorapplication", name="admin_notice_error",
            field=models.CharField(max_length=120, blank=True, editable=False),
        ),
    ]
