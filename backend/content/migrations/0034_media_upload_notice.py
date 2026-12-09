from django.conf import settings
from django.db import migrations, models
from django.db.models.deletion import SET_NULL
from django.utils.timezone import now


def protect_recipient_data(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    model = apps.get_model("content", "MediaUploadNotice")
    table = schema_editor.quote_name(model._meta.db_table)
    schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    schema_editor.execute(f"REVOKE ALL PRIVILEGES ON TABLE {table} FROM PUBLIC")
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN (%s, %s)", ["anon", "authenticated"])
        roles = [row[0] for row in cursor.fetchall()]
    for role in roles:
        schema_editor.execute(f"REVOKE ALL PRIVILEGES ON TABLE {table} FROM {schema_editor.quote_name(role)}")


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0033_requested_video_s3_provider"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="MediaUploadNotice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("lesson", "Course lesson video"), ("request", "Requested lesson video")], max_length=8)),
                ("audience", models.CharField(choices=[("tutor", "Uploader"), ("reviewer", "Media reviewer")], max_length=8)),
                ("record_id", models.UUIDField()),
                ("upload_id", models.UUIDField()),
                ("recipient", models.EmailField(max_length=254)),
                ("state", models.CharField(choices=[("pending", "Pending"), ("sent", "Accepted by email backend"), ("cancelled", "No longer eligible")], default="pending", max_length=10)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("next_attempt_at", models.DateTimeField(default=now)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("uploader", models.ForeignKey(null=True, on_delete=SET_NULL, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "indexes": [models.Index(fields=["state", "next_attempt_at"], name="media_upload_notice_pending")],
                "constraints": [models.UniqueConstraint(fields=("kind", "upload_id", "audience"), name="unique_media_upload_audience")],
            },
        ),
        migrations.RunPython(protect_recipient_data, migrations.RunPython.noop),
    ]
