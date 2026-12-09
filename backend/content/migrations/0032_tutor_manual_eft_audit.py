from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("content", "0031_tutor_application_admin_notice")]

    operations = [
        migrations.AddField(
            model_name="tutorpayout",
            name="recorded_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="tutorpayout",
            name="recorded_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="tutorpayout",
            constraint=models.UniqueConstraint(
                fields=("provider_reference",),
                condition=models.Q(provider_name="Amaris manual EFT") & ~models.Q(provider_reference=""),
                name="tutor_manual_eft_reference_unique",
            ),
        ),
    ]
