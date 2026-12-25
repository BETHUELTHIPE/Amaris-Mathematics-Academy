from django.db import migrations
from django.utils import timezone


def number_existing_people(apps, schema_editor):
    """Everyone who joined before numbers existed gets one. Nobody is emailed by this."""
    using = schema_editor.connection.alias

    def number(prefix, day, pk):
        return f"{prefix}-{timezone.localtime(day).year}-{pk:05d}"

    students = apps.get_model("content", "StudentRecord").objects.using(using)
    for pk, day in students.filter(student_number=None).values_list("pk", "created_at"):
        students.filter(pk=pk).update(student_number=number("STU", day, pk))

    records = apps.get_model("content", "TutorRecord").objects.using(using)
    users = apps.get_model("auth", "User").objects.using(using)
    for user in users.filter(groups__name="Tutors", is_active=True).order_by("date_joined", "pk"):
        name = f"{user.first_name} {user.last_name}".strip() or user.username
        # The approval date was never kept, so the day the account was made is the closest.
        record = records.create(tutor=user, name=name, email=user.email, joined_at=user.date_joined)
        records.filter(pk=record.pk).update(tutor_number=number("TUT", user.date_joined, record.pk))


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0065_student_and_tutor_numbers"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [migrations.RunPython(number_existing_people, migrations.RunPython.noop)]
