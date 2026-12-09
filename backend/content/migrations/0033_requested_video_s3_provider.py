from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0032_tutor_manual_eft_audit")]

    operations = [
        migrations.AlterField(
            model_name="videorequest",
            name="video_provider",
            field=models.CharField(
                choices=[
                    ("youtube", "YouTube unlisted"),
                    ("direct", "Private direct video"),
                    ("private_s3", "Private AWS S3 tutor upload"),
                ],
                default="youtube",
                max_length=12,
            ),
        )
    ]
