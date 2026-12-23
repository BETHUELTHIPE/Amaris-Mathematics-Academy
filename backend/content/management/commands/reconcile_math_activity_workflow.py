"""Check recent classroom workflow invariants without sending student data."""

import json
from datetime import datetime, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, F, Q
from django.utils import timezone

from content.math_activity_models import MathTutorActivity as Activity
from content.math_tutor_assets import MathTutorAsset as Asset


class Command(BaseCommand):
    help = "Reconcile recent Classroom milestone records and emit only an aggregate health summary."

    def add_arguments(self, parser):
        parser.add_argument("--end", required=True, help="Aware ISO timestamp supplied by the scheduled interval.")

    def handle(self, *args, **options):
        try:
            end = datetime.fromisoformat(options["end"])
        except ValueError:
            raise CommandError("Use an aware completed interval end.") from None
        if timezone.is_naive(end) or end > timezone.now():
            raise CommandError("Use an aware completed interval end.")
        rows = Activity.objects.filter(started_at__gte=end - timedelta(hours=48), started_at__lt=end)
        summaries = rows.aggregate(
            assigned=Count("pk"),
            writing=Count("pk", filter=Q(writing_at__lt=end)),
            submitted=Count("pk", filter=Q(submitted_at__lt=end)),
            marked=Count("pk", filter=Q(marked_at__lt=end)),
            corrections=Count("pk", filter=Q(corrections_at__lt=end)),
            complete=Count("pk", filter=Q(completed_at__lt=end)),
            awaiting_mark=Count(
                "pk",
                filter=Q(submitted_at__lt=end) & (Q(marked_at__isnull=True) | Q(marked_at__gte=end)),
            ),
        )
        broken = rows.filter(
            Q(submitted_photo__isnull=False)
            & (~Q(submitted_photo__student_id=F("student_id")) | ~Q(submitted_photo__kind=Asset.Kind.SOURCE))
            | Q(completed_at__isnull=False)
            & (Q(submitted_at__isnull=True) | Q(corrections_at__isnull=True) | ~Q(completed_at=F("corrections_at")))
            | Q(status=Activity.Status.FINAL, submitted_photo__isnull=False) & ~Q(photo_id=F("submitted_photo_id")),
        ).exists()
        wrong_video_owner = (
            Asset.objects.filter(
                generation__activity__in=rows,
                kind=Asset.Kind.LESSON,
            )
            .exclude(student_id=F("generation__activity__student_id"))
            .exists()
        )
        if broken or wrong_video_owner:
            raise CommandError("Inconsistent AI Classroom workflow milestones; inspect privately.")
        summaries["ready_videos_current"] = (
            Asset.objects.filter(
                generation__activity__in=rows,
                kind=Asset.Kind.LESSON,
                status=Asset.Status.READY,
            )
            .values("generation__activity_id")
            .distinct()
            .count()
        )
        self.stdout.write(json.dumps(summaries, sort_keys=True))
