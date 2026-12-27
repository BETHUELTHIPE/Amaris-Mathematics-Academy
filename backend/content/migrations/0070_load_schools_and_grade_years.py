from django.db import migrations
from django.utils import timezone

from content.school_list import load_schools


def load(apps, schema_editor):
    load_schools(apps.get_model("content", "School"), schema_editor.connection.alias)


def fill_grade_years(apps, schema_editor):
    """A grade saved before this release was right for the year in which the student registered."""
    students = apps.get_model("content", "StudentRecord").objects.using(schema_editor.connection.alias)
    for pk, day in students.filter(grade_year=None).exclude(curriculum="").values_list("pk", "created_at"):
        students.filter(pk=pk).update(grade_year=timezone.localtime(day).year)


class Migration(migrations.Migration):
    dependencies = [("content", "0069_schools_and_new_school_year")]

    operations = [
        migrations.RunPython(load, migrations.RunPython.noop),
        migrations.RunPython(fill_grade_years, migrations.RunPython.noop),
    ]
