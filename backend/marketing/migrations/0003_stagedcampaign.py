from django.db import migrations, models
from django.db.models import deletion


class Migration(migrations.Migration):
    dependencies = [("marketing", "0002_private_campaign_permissions"), ("content", "0003_announcement_announcement_live_idx_and_more")]

    operations = [
        migrations.AddField(
            model_name="campaignbrief", name="reuse_until",
            field=models.DateField(
                null=True, blank=True, help_text="Optional end date for reusing these reviewed facts in staging campaigns.",
            ),
        ),
        migrations.AddField(
            model_name="campaignbrief", name="allow_staging_schedule",
            field=models.BooleanField(
                default=False, db_default=False, help_text="Allow this brief to be scheduled on AWS ECS staging after review.",
            ),
        ),
        migrations.CreateModel(
            name="StagedCampaign",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("slot", models.DateField(unique=True)),
                ("copy_digest", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("announcement", models.OneToOneField(on_delete=deletion.PROTECT, to="content.announcement")),
                ("brief", models.ForeignKey(on_delete=deletion.PROTECT, to="marketing.campaignbrief")),
            ],
            options={"default_permissions": ()},
        ),
    ]
