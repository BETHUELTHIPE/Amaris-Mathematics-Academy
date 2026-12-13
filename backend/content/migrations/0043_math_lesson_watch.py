import django.db.models.deletion
from django.db import migrations, models


def enable_rls(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("ALTER TABLE content_mathlessonwatch ENABLE ROW LEVEL SECURITY")


class Migration(migrations.Migration):
    dependencies = [("content", "0042_merge_ai_tutor_workflow_presence")]
    operations = [
        migrations.CreateModel(
            name="MathLessonWatch",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("email_fingerprint", models.CharField(blank=True, max_length=64)),
                ("duration_ms", models.PositiveIntegerField(default=0)),
                ("prefix_ms", models.PositiveIntegerField(default=0)),
                ("started_at", models.DateTimeField()),
                ("last_advance_at", models.DateTimeField()),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("reminder_claimed_at", models.DateTimeField(blank=True, null=True)),
                ("reminder_sent_at", models.DateTimeField(blank=True, null=True)),
                ("congrats_claimed_at", models.DateTimeField(blank=True, null=True)),
                ("congrats_sent_at", models.DateTimeField(blank=True, null=True)),
                ("asset", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="classroom_watch", to="content.mathtutorasset")),
            ],
            options={"indexes": [models.Index(fields=["last_advance_at"], name="math_watch_advance_idx")]},
        ),
        migrations.RunPython(enable_rls, migrations.RunPython.noop),
    ]
