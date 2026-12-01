import uuid
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def protect(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    table = schema_editor.quote_name("content_tutorpersonnelrecord")
    schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM PUBLIC")
    for role in ("anon", "authenticated"):
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=%s)", [role])
            exists = cursor.fetchone()[0]
        if exists:
            schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {schema_editor.quote_name(role)}")


class Migration(migrations.Migration):
    dependencies = [("content", "0029_homework_primary_secondary"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="TutorPersonnelRecord",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("kind", models.CharField(choices=[("contract", "Employment agreement"), ("leave", "Leave request"), ("resignation", "Resignation notice")], max_length=16)),
                ("status", models.CharField(choices=[("offered", "Awaiting acceptance"), ("accepted", "Accepted by tutor"), ("submitted", "Submitted for review"), ("approved", "Approved / acknowledged"), ("declined", "Declined")], default="offered", max_length=16)),
                ("body", models.TextField(max_length=12000)),
                ("start_date", models.DateField(blank=True, null=True)),
                ("end_date", models.DateField(blank=True, null=True)),
                ("signed_name", models.CharField(blank=True, editable=False, max_length=160)),
                ("tutor_email", models.EmailField(blank=True, editable=False, max_length=254)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("reviewed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("pdf", models.BinaryField(blank=True, editable=False, null=True)),
                ("sha256", models.CharField(blank=True, editable=False, max_length=64)),
                ("primary_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("backup_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("emailed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("attempts", models.PositiveIntegerField(default=0, editable=False)),
                ("retry_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now, editable=False)),
                ("tutor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ("reviewed_by", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("issued_by", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at"], "verbose_name": "Tutor personnel form", "verbose_name_plural": "Tutor personnel forms"},
        ),
        migrations.RunPython(protect, migrations.RunPython.noop),
    ]
