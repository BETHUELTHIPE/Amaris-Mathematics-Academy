import django.db.models.deletion
from uuid import uuid4

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0043_math_lesson_watch")]

    operations = [
        migrations.AddField(
            model_name="mathtutorguardianauthorization",
            name="correction_notices_allowed",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="MathCorrectionReadyNotice",
            fields=[
                ("id", models.UUIDField(default=uuid4, editable=False, primary_key=True, serialize=False)),
                ("audience", models.CharField(choices=[("student", "Student"), ("guardian", "Authorized parent or guardian"), ("admin", "Authorized Amaris administrator")], max_length=8)),
                ("state", models.CharField(choices=[("pending", "Waiting for delivery"), ("claimed", "Delivery claimed"), ("sent", "SMTP accepted"), ("withheld", "Withheld"), ("uncertain", "Delivery uncertain; do not automatically resend")], default="pending", max_length=9)),
                ("recipient_fingerprint", models.CharField(blank=True, max_length=64)),
                ("guardian_authorization_id", models.UUIDField(blank=True, null=True)),
                ("reason", models.CharField(blank=True, max_length=32)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("available_at", models.DateTimeField()),
                ("claim_at", models.DateTimeField(blank=True, null=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("asset", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="correction_ready_notices", to="content.mathtutorasset")),
            ],
            options={
                "indexes": [models.Index(fields=["state", "available_at"], name="correction_notice_due_idx")],
                "constraints": [models.UniqueConstraint(fields=("asset", "audience"), name="correction_notice_asset_audience")],
            },
        ),
    ]
