from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F, Q
from django.utils import timezone

from content.math_lesson_watch_models import MathLessonWatch as Watch


class Command(BaseCommand):
    help = "Check recent correction-viewing consistency without exporting learner details."

    def handle(self, *args, **options):
        rows = Watch.objects.filter(last_advance_at__gte=timezone.now() - timedelta(days=7))
        inconsistent = rows.filter(
            Q(finished_at__lt=F("started_at"))
            | Q(congrats_sent_at__isnull=False, finished_at__isnull=True)
            | Q(reminder_sent_at__gt=F("finished_at"))
            | Q(last_advance_at__lt=F("started_at"))
        ).count()
        self.stdout.write(f"Classroom watch audit: recent={rows.count()} inconsistent={inconsistent}")
        if inconsistent:
            raise CommandError("Inspect classroom watch records privately.")
