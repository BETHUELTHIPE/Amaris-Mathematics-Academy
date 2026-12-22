from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0031_tutor_application_admin_notice")]

    operations = [
        migrations.AlterField(
            model_name="libraryresource",
            name="resource_type",
            field=models.CharField(
                choices=[
                    ("textbook", "Textbook"),
                    ("past_paper", "Past exam paper"),
                    ("memorandum", "Memorandum"),
                    ("worksheet", "Worksheet"),
                    ("notes", "Study notes"),
                    ("other", "Other document"),
                ],
                max_length=20,
            ),
        ),
    ]
