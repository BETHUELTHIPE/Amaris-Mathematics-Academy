import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def protect_review(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    table = schema_editor.quote_name(apps.get_model("content", "MathActivityReview")._meta.db_table)
    schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM PUBLIC")
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")
        roles = [schema_editor.quote_name(role) for (role,) in cursor.fetchall()]
    if roles:
        schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {', '.join(roles)}")


class Migration(migrations.Migration):
    dependencies = [("content", "0039_merge_math_activity_guardian"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="MathActivityReview",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("activity", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="mark_review", to="content.mathtutoractivity")),
                ("reason", models.CharField(max_length=600)),
                ("status", models.CharField(max_length=12, default="pending", choices=[("pending","Awaiting review"),
                    ("confirmed","Mark confirmed"),("voided","Mark withdrawn")])),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("reviewed_at", models.DateTimeField(null=True, blank=True)),
                ("reviewed_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, null=True,
                    blank=True, related_name="math_activity_decisions", to=settings.AUTH_USER_MODEL)),
                ("staff_note", models.CharField(max_length=600, blank=True)),
            ],
            options={"ordering":("-created_at",),"verbose_name":"Classroom mark review","verbose_name_plural":"Classroom mark reviews",
                "constraints":[models.CheckConstraint(
                    condition=models.Q(status="pending",reviewed_at__isnull=True,reviewed_by__isnull=True)
                    | models.Q(status__in=["confirmed","voided"],reviewed_at__isnull=False,reviewed_by__isnull=False),
                    name="math_activity_review_decision_fields",
                )]},
        ),
        migrations.RunPython(protect_review, migrations.RunPython.noop),
    ]
