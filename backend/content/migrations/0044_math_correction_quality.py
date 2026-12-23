from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0043_math_lesson_watch")]

    operations = [
        migrations.AddField("mathtutorgeneration", "stage", models.CharField(
            max_length=12, blank=True, default="", choices=[
                ("queued", "Queued"), ("checking", "Checking marked work"), ("rendering", "Creating correction"),
                ("verifying", "Verifying correction"), ("saving", "Saving privately"), ("ready", "Verified and ready"),
                ("failed", "Correction unavailable"),
            ],
        )),
        migrations.AddField("mathtutorgeneration", "claimed_at", models.DateTimeField(null=True, blank=True)),
        migrations.AddField("mathtutorgeneration", "render_claim", models.UUIDField(null=True, blank=True)),
        migrations.AddField("mathtutorgeneration", "render_attempts", models.PositiveSmallIntegerField(default=0)),
        migrations.AddField("mathtutorgeneration", "context_digest", models.CharField(max_length=64, blank=True, default="")),
        migrations.AddField("mathtutorgeneration", "verification_digest", models.CharField(max_length=64, blank=True, default="")),
        migrations.AddField("mathtutorgeneration", "verified_at", models.DateTimeField(null=True, blank=True)),
        migrations.AddConstraint("mathtutorgeneration", models.CheckConstraint(
            condition=(models.Q(stage="ready", verified_at__isnull=False, verification_digest__regex=r"^[a-f0-9]{64}$")
                       | (~models.Q(stage="ready") & models.Q(verified_at__isnull=True, verification_digest=""))),
            name="math_correction_verified_ready",
        )),
    ]
