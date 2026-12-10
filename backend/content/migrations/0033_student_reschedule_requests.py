import django.db.models.deletion
from django.db import migrations, models


def protect_request_table(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    table = schema_editor.quote_name(apps.get_model("content", "StudentRescheduleRequest")._meta.db_table)
    schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    schema_editor.execute(f"REVOKE ALL PRIVILEGES ON TABLE {table} FROM PUBLIC")
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        roles = cursor.fetchall()
    for (role,) in roles:
        schema_editor.execute(f"REVOKE ALL PRIVILEGES ON TABLE {table} FROM {schema_editor.quote_name(role)}")


class Migration(migrations.Migration):
    dependencies = [("content", "0032_tutor_manual_eft_audit")]

    operations = [
        migrations.CreateModel(
            name="StudentRescheduleRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("cancelled_at", models.DateTimeField(blank=True, null=True)),
                ("booking", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                    related_name="student_reschedule_requests", to="content.liveclassbooking")),
                ("original_slot", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="content.tutoravailabilityslot")),
                ("requested_slot", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="content.tutoravailabilityslot")),
            ],
            options={
                "ordering": ("-created_at", "-pk"),
                "constraints": [models.UniqueConstraint(condition=models.Q(cancelled_at__isnull=True),
                    fields=("booking",), name="student_reschedule_one_open")],
            },
        ),
        migrations.RunPython(protect_request_table, migrations.RunPython.noop),
    ]
