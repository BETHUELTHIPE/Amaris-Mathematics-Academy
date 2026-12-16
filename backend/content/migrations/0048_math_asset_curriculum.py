from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0047_math_topic_duration")]

    operations = [
        migrations.AddField(
            model_name="mathtutorasset",
            name="curriculum",
            field=models.CharField(blank=True, default="", max_length=8),
        ),
    ]
