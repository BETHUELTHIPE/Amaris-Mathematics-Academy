from django.db import migrations

TABLES = ("content_mathcorrectionreadynotice", "content_tutorteachingscope")


def protect(apps, schema_editor):
    # Supabase can expose tables in the public schema unless row security is on. Django connects as the owner.
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        roles = ["PUBLIC", *(schema_editor.quote_name(name) for (name,) in cursor.fetchall())]
    for table in TABLES:
        schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {', '.join(roles)}")


class Migration(migrations.Migration):
    dependencies = [("content", "0050_merge_library_storage_routing")]
    operations = [migrations.RunPython(protect, migrations.RunPython.noop)]
