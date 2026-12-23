from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0046_math_topic_request")]
    operations = [
        migrations.AddField(
            model_name="mathtutorgeneration",
            name="topic_duration_ms",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="mathtutorgeneration",
            constraint=models.CheckConstraint(
                condition=models.Q(topic_duration_ms__isnull=True) | models.Q(topic_duration_ms__range=(1, 900000)),
                name="math_topic_duration_under_ceiling",
            ),
        ),
    ]
