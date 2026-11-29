from django.db import migrations


def protect_whatsapp(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        roles = [schema_editor.quote_name(name) for (name,) in cursor.fetchall()]
    for table in ("content_whatsapppreference", "content_whatsappdelivery"):
        name = schema_editor.quote_name(table)
        schema_editor.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
        schema_editor.execute(f"REVOKE ALL ON TABLE {name} FROM PUBLIC")
        sequence = schema_editor.quote_name(table + "_id_seq")
        schema_editor.execute(f"REVOKE ALL ON SEQUENCE {sequence} FROM PUBLIC")
        for role in roles:
            schema_editor.execute(f"REVOKE ALL ON TABLE {name} FROM {role}")
            schema_editor.execute(f"REVOKE ALL ON SEQUENCE {sequence} FROM {role}")


class Migration(migrations.Migration):
    dependencies = [("content", "0028_whatsapp_notifications")]
    operations = [migrations.RunPython(protect_whatsapp, migrations.RunPython.noop)]
