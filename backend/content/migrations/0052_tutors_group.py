from django.db import migrations


def create_group(apps, schema_editor):
    # Approving a tutor means adding them to this group. The group itself holds no admin permissions.
    apps.get_model("auth", "Group").objects.using(schema_editor.connection.alias).get_or_create(name="Tutors")


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0051_protect_new_private_tables"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]
    # Reversing keeps the group: it may already have members.
    operations = [migrations.RunPython(create_group, migrations.RunPython.noop)]
