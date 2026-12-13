"""App-only and ephemeral; no grants for the Supabase client-facing roles."""

import django.db.models.deletion
from django.db import migrations, models


def protect_presence(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    table = schema_editor.quote_name(apps.get_model("content", "MathTutorPresence")._meta.db_table)
    schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM PUBLIC")
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")
        roles = [schema_editor.quote_name(role) for (role,) in cursor.fetchall()]
    if roles:
        schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {', '.join(roles)}")


class Migration(migrations.Migration):
    dependencies = [("content", "0040_math_activity_review")]
    operations = [
        migrations.CreateModel(
            name="MathTutorPresence",
            fields=[
                ("student", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name="+",
                    serialize=False, to="content.studentrecord",
                )),
                ("last_seen", models.DateTimeField(db_index=True)),
            ],
        ),
        migrations.RunPython(protect_presence, migrations.RunPython.noop),
    ]
