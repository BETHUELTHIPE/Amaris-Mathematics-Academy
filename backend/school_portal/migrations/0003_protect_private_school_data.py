from django.db import migrations


def secure(apps, schema_editor):
    # These tables are never intended for direct browser/PostgREST access.
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        api_roles = [schema_editor.quote_name(row[0]) for row in cursor.fetchall()]
        for model in apps.get_app_config("school_portal").get_models():
            quoted = schema_editor.quote_name(model._meta.db_table)
            schema_editor.execute(f"ALTER TABLE {quoted} ENABLE ROW LEVEL SECURITY")
            for role in ["PUBLIC", *api_roles]:
                schema_editor.execute(f"REVOKE ALL ON TABLE {quoted} FROM {role}")


class Migration(migrations.Migration):
    dependencies = [("school_portal", "0002_seed_school_levels")]
    operations = [migrations.RunPython(secure, migrations.RunPython.noop)]
