"""Persist verified student workflow milestones without changing past dates."""
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("content", "0040_math_activity_review")]
    operations = [
        migrations.AddField("mathtutoractivity", "writing_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("mathtutoractivity", "submitted_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("mathtutoractivity", "completed_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            "mathtutoractivity", "submitted_photo",
            models.OneToOneField(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="submitted_activity", to="content.mathtutorasset",
            ),
        ),
        migrations.AddField(
            "mathtutorgeneration", "activity",
            models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="content.mathtutoractivity",
            ),
        ),
        migrations.AddConstraint(
            "mathtutoractivity",
            models.CheckConstraint(
                condition=(models.Q(submitted_at__isnull=True, submitted_photo__isnull=True)
                           | models.Q(submitted_at__isnull=False, submitted_photo__isnull=False,
                                      submitted_at__gte=models.F("started_at"), submitted_at__lte=models.F("deadline_at"))),
                name="math_activity_valid_submission",
            ),
        ),
        migrations.AddIndex("mathtutoractivity", models.Index(fields=["started_at"], name="math_activity_started_idx")),
    ]
