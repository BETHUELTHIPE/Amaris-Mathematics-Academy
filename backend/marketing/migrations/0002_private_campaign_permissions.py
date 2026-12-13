from django.db import migrations


def restrict_public_database_access(apps, schema_editor):
    """Keep the admin-only table and sequence out of Supabase's client API."""
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("REVOKE ALL ON TABLE marketing_campaignbrief FROM PUBLIC")
        cursor.execute("REVOKE ALL ON SEQUENCE marketing_campaignbrief_id_seq FROM PUBLIC")
        for role in ("anon", "authenticated", "service_role"):
            cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname = %s)", [role])
            if cursor.fetchone()[0]:
                quoted = schema_editor.quote_name(role)
                cursor.execute(f"REVOKE ALL ON TABLE marketing_campaignbrief FROM {quoted}")
                cursor.execute(f"REVOKE ALL ON SEQUENCE marketing_campaignbrief_id_seq FROM {quoted}")


class Migration(migrations.Migration):
    dependencies = [("marketing", "0001_initial")]
    operations = [migrations.RunPython(restrict_public_database_access, migrations.RunPython.noop)]
