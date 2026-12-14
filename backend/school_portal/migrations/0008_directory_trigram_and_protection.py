from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations


class RetainTrigramExtension(TrigramExtension):
    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        # This extension may be shared by unrelated features in the same database.
        return


def secure(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace "
                       "WHERE e.extname='pg_trgm'")
        scope = schema_editor.quote_name(cursor.fetchone()[0])
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        api_roles = [schema_editor.quote_name(row[0]) for row in cursor.fetchall()]
    table = schema_editor.quote_name(apps.get_model("school_portal", "DirectoryEntry")._meta.db_table)
    schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for role in ["PUBLIC", *api_roles]:
        schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {role}")
    for column in ("name", "town"):
        index = schema_editor.quote_name(f"school_directory_{column}_trgm")
        schema_editor.execute(f"CREATE INDEX IF NOT EXISTS {index} ON {table} USING GIN ({column} {scope}.gin_trgm_ops)")


class Migration(migrations.Migration):
    dependencies = [("school_portal", "0007_institution_directory")]
    operations = [RetainTrigramExtension(), migrations.RunPython(secure, migrations.RunPython.noop)]
