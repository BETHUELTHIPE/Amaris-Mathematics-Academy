import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("school_portal", "0013_institution_reported_identifier"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TutorReportContact",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("cell", models.CharField(
                    blank=True, max_length=12,
                    validators=[django.core.validators.RegexValidator(
                        r"^(?:0|\+27)[1-9][0-9]{8}$", "Enter an SA cell number in 0XX or +27 format."
                    )],
                )),
                ("user", models.OneToOneField(
                    to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.CASCADE,
                    related_name="tutor_report_contact",
                    limit_choices_to={"groups__name": "Tutors", "is_active": True},
                )),
            ],
        ),
    ]
