from django.conf import settings
from django.core.validators import MaxValueValidator
from django.db import migrations, models
import django.db.models.deletion


def protect_academic_records(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    table = schema_editor.quote_name("content_tutoracademicrecord")
    schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM PUBLIC")
    for role in ("anon", "authenticated"):
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname = %s)", [role])
            exists = cursor.fetchone()[0]
        if exists:
            schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {schema_editor.quote_name(role)}")


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0026_library_resources"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="TutorAcademicRecord",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("attendance", models.CharField(blank=True, choices=[("attended", "Attended"), ("missed", "Missed"), ("excused", "Excused")], default="", max_length=12)),
                ("homework", models.CharField(blank=True, choices=[("assigned", "Assigned, not submitted"), ("submitted", "Submitted")], default="", max_length=12)),
                ("score", models.PositiveSmallIntegerField(blank=True, null=True, validators=[MaxValueValidator(100)])),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("booking", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="academic_record", to="content.liveclassbooking")),
                ("recorded_by", models.ForeignKey(editable=False, on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(score__isnull=True) | models.Q(score__lte=100), name="tutor_academic_score_range"),
                    models.CheckConstraint(condition=models.Q(attendance__in=("", "attended", "missed", "excused")), name="tutor_academic_attendance_valid"),
                    models.CheckConstraint(condition=models.Q(homework__in=("", "assigned", "submitted")), name="tutor_academic_homework_valid"),
                ]
            },
        ),
        migrations.RunPython(protect_academic_records, migrations.RunPython.noop),
    ]
