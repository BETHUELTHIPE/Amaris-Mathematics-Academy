from django.db import migrations, models

import content.library_models
import content.library_storage


class Migration(migrations.Migration):
    dependencies = [("content", "0033_student_curriculum_scope")]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="libraryresource",
                    name="file",
                    field=models.FileField(
                        storage=content.library_storage.RoutedLibraryStorage(),
                        upload_to=content.library_models.library_upload_path,
                        validators=[content.library_models.validate_library_file],
                    ),
                ),
            ],
        ),
    ]
