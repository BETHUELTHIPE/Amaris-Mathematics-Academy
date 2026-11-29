from django.db import migrations


def protect_feedback(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        roles = [schema_editor.quote_name(name) for (name,) in cursor.fetchall()]
    for table in ("feedback_happyform", "feedback_feedbackfollowup"):
        name = schema_editor.quote_name(table)
        schema_editor.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
        schema_editor.execute(f"REVOKE ALL ON TABLE {name} FROM PUBLIC")
        for role in roles:
            schema_editor.execute(f"REVOKE ALL ON TABLE {name} FROM {role}")
    sequence = schema_editor.quote_name("feedback_feedbackfollowup_id_seq")
    schema_editor.execute(f"REVOKE ALL ON SEQUENCE {sequence} FROM PUBLIC")
    for role in roles:
        schema_editor.execute(f"REVOKE ALL ON SEQUENCE {sequence} FROM {role}")


class Migration(migrations.Migration):
    dependencies = [("feedback", "0002_feedbackfollowup")]
    operations = [migrations.RunPython(protect_feedback, migrations.RunPython.noop)]
