import uuid

import django.db.models.deletion
from django.db import migrations, models


def protect(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        roles = ["PUBLIC", *(schema_editor.quote_name(row[0]) for row in cursor.fetchall())]
        for name in ("ReportRun", "ReportNotificationLog"):
            table = apps.get_model("school_portal", name)._meta.db_table
            schema_editor.execute(f"ALTER TABLE {schema_editor.quote_name(table)} ENABLE ROW LEVEL SECURITY")
            cursor.execute("SELECT pg_get_serial_sequence(%s, 'id')", [table])
            sequence = cursor.fetchone()[0]
            for role in roles:
                schema_editor.execute(f"REVOKE ALL ON TABLE {schema_editor.quote_name(table)} FROM {role}")
                if sequence:
                    quoted = ".".join(schema_editor.quote_name(part) for part in sequence.split("."))
                    schema_editor.execute(f"REVOKE ALL ON SEQUENCE {quoted} FROM {role}")


class Migration(migrations.Migration):
    dependencies = [("school_portal", "0010_activityevent_and_school_audit")]
    operations = [
        migrations.CreateModel(
            name="ReportRun",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("report_type", models.CharField(default="WEEKLY", max_length=16)),
                ("period_start", models.DateTimeField()),
                ("period_end", models.DateTimeField()),
                (
                    "status",
                    models.CharField(
                        choices=[("RUNNING", "Running"), ("SUCCEEDED", "Succeeded"), ("FAILED", "Failed")],
                        default="RUNNING",
                        max_length=10,
                    ),
                ),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("next_retry_at", models.DateTimeField(blank=True, null=True)),
                ("counts", models.JSONField(default=dict)),
                ("artifacts", models.JSONField(default=dict)),
                ("figures", models.JSONField(default=dict)),
                ("failure_code", models.CharField(blank=True, max_length=64)),
                ("started_at", models.DateTimeField(auto_now_add=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "ordering": ("-period_start",),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("report_type", "period_start"), name="school_report_once_per_period"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("period_end__gt", models.F("period_start"))),
                        name="school_report_ordered_period",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="ReportNotificationLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("audience", models.CharField(max_length=10)),
                ("address", models.EmailField(max_length=254)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Queued"),
                            ("SENDING", "Submission uncertain; do not replay"),
                            ("SENT", "Accepted by mail server"),
                            ("FAILED", "Known not sent"),
                            ("CANCELLED", "Recipient no longer eligible"),
                        ],
                        default="PENDING",
                        max_length=10,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("accepted_at", models.DateTimeField(blank=True, null=True)),
                (
                    "run",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="notifications",
                        to="school_portal.reportrun",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("run", "audience", "address"), name="school_report_mail_once")
                ],
                "indexes": [models.Index(fields=["status", "created_at"], name="school_report_mail_pending")],
            },
        ),
        migrations.RunPython(protect, migrations.RunPython.noop),
    ]
