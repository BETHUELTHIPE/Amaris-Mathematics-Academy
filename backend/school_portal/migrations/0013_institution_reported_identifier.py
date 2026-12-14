from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("school_portal", "0012_paid_school_course_grant")]

    operations = [
        migrations.AddField(
            model_name="institution",
            name="reported_identifier",
            field=models.CharField(blank=True, db_default="", max_length=40),
        ),
    ]
