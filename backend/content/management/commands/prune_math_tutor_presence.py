"""Bound the retention of stale workspace presence rows."""

from django.core.management.base import BaseCommand
from django.utils import timezone

from ...math_tutor_presence import RECORD_RETENTION
from ...math_tutor_presence_models import MathTutorPresence


class Command(BaseCommand):
    help = "Remove expired AI Tutor presence rows without logging learner identifiers."

    def handle(self, **options):
        old = MathTutorPresence.objects.filter(last_seen__lt=timezone.now() - RECORD_RETENTION)
        ids = list(old.order_by("last_seen").values_list("student_id", flat=True)[:500])
        count, _ = old.filter(student_id__in=ids).delete()
        self.stdout.write(f"Expired AI Tutor presence rows removed: {count}")
