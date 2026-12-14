from django.db import migrations, models


def protect_log(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    table = apps.get_model("school_backups", "BackupLog")._meta.db_table
    quoted = schema_editor.quote_name(table)
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')"
        )
        roles = [
            "PUBLIC",
            *(schema_editor.quote_name(role) for (role,) in cursor.fetchall()),
        ]
        schema_editor.execute(f"ALTER TABLE {quoted} ENABLE ROW LEVEL SECURITY")
        cursor.execute("SELECT pg_get_serial_sequence(%s, 'id')", [table])
        sequence = cursor.fetchone()[0]
        for role in roles:
            schema_editor.execute(f"REVOKE ALL ON TABLE {quoted} FROM {role}")
            if sequence:
                name = ".".join(
                    schema_editor.quote_name(part) for part in sequence.split(".")
                )
                schema_editor.execute(f"REVOKE ALL ON SEQUENCE {name} FROM {role}")


class Migration(migrations.Migration):
    initial = True
    dependencies = ()
    operations = (
        migrations.CreateModel(
            name="BackupLog",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "operation",
                    models.CharField(
                        choices=[
                            ("BACKUP", "Nightly backup"),
                            ("RESTORE", "Restore rehearsal"),
                        ],
                        max_length=10,
                    ),
                ),
                ("local_date", models.DateField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("RUNNING", "Running"),
                            ("SUCCEEDED", "Succeeded"),
                            ("FAILED", "Failed"),
                        ],
                        default="RUNNING",
                        max_length=10,
                    ),
                ),
                ("started_at", models.DateTimeField()),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("object_key", models.CharField(blank=True, max_length=128)),
                ("version", models.CharField(blank=True, max_length=1024)),
                ("sha256", models.CharField(blank=True, max_length=64)),
                ("byte_count", models.PositiveBigIntegerField(default=0)),
                ("failure_code", models.CharField(blank=True, max_length=48)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("operation", "local_date"),
                        name="school_backup_once_per_day",
                    )
                ],
                "ordering": ("-local_date", "-pk"),
            },
        ),
        migrations.RunPython(protect_log, migrations.RunPython.noop),
    )
