from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0028_homework_zoom_evidence")]
    operations = [
        migrations.AddField(model_name="tutoracademicrecord", name="homework_sha256", field=models.CharField(blank=True, max_length=64)),
        migrations.AddField(model_name="tutoracademicrecord", name="homework_primary_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="tutoracademicrecord", name="homework_backup_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="tutoracademicrecord", name="homework_backup_attempts", field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name="tutoracademicrecord", name="homework_backup_retry_at", field=models.DateTimeField(blank=True, null=True)),
    ]
