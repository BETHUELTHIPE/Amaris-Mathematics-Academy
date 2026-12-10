"""Join the two additive staging QA migrations without altering existing rows."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0033_curriculum_subscriptions_sandbox"),
        ("content", "0033_student_reschedule_requests"),
    ]
    operations = []
