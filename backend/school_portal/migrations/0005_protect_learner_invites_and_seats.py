from django.db import migrations


def secure(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        roles = ["PUBLIC", *(schema_editor.quote_name(row[0]) for row in cursor.fetchall())]
        for name in ("LearnerSetupInvite", "SchoolInvoiceSeat"):
            table = apps.get_model("school_portal", name)._meta.db_table
            schema_editor.execute(f"ALTER TABLE {schema_editor.quote_name(table)} ENABLE ROW LEVEL SECURITY")
            cursor.execute("SELECT pg_get_serial_sequence(%s, 'id')", [table])
            sequence = cursor.fetchone()[0]
            for role in roles:
                schema_editor.execute(f"REVOKE ALL ON TABLE {schema_editor.quote_name(table)} FROM {role}")
                if sequence:
                    quoted = ".".join(schema_editor.quote_name(part) for part in sequence.split("."))
                    schema_editor.execute(f"REVOKE ALL ON SEQUENCE {quoted} FROM {role}")


class Migration(migrations.Migration):
    dependencies = [("school_portal", "0004_learnerenrollment_adult_consent_version_and_more")]
    operations = [migrations.RunPython(secure, migrations.RunPython.noop)]
