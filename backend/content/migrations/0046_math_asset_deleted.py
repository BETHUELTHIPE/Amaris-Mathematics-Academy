from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0045_merge_verified_correction")]
    operations = [
        migrations.AlterField(
            model_name="mathtutorasset", name="status",
            field=models.CharField(max_length=8, default="pending", choices=[
                ("pending", "Uploading"), ("ready", "Ready"), ("deleted", "Deleted by student"),
            ]),
        ),
    ]
