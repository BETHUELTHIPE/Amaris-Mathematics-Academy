from django.db import migrations, models
import content.tutor_academic_models


class Migration(migrations.Migration):
    dependencies = [("content", "0027_tutor_academic_records")]
    operations = [
        migrations.AddField(
            model_name="tutoracademicrecord", name="homework_file",
            field=models.FileField(blank=True, storage=content.tutor_academic_models.homework_storage, upload_to=content.tutor_academic_models.homework_path),
        ),
        migrations.AddField(model_name="tutoracademicrecord", name="homework_original_name", field=models.CharField(blank=True, max_length=255)),
        migrations.AddField(model_name="tutoracademicrecord", name="homework_submitted_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="tutoracademicrecord", name="zoom_joined_at", field=models.DateTimeField(blank=True, null=True)),
    ]
