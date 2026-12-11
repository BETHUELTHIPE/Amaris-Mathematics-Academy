from django.db import migrations, models

from content.services.announcement_storage import AnnouncementMediaStorage


class Migration(migrations.Migration):
    dependencies = [("content", "0032_tutor_manual_eft_audit")]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="announcementmedia",
                    name="file",
                    field=models.FileField(
                        storage=AnnouncementMediaStorage(), upload_to="marketing/announcements/%Y/%m/"
                    ),
                )
            ],
        )
    ]
