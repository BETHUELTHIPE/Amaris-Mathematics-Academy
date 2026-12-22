from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0045_merge_verified_correction")]
    operations = [
        migrations.AddField(
            model_name="mathtutorgeneration", name="topic_request",
            field=models.JSONField(default=dict, blank=True),
        ),
    ]
