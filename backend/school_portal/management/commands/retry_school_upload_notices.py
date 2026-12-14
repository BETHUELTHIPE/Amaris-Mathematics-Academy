from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from school_portal.models import NotificationLog, UploadJob
from school_portal.tasks import notify_learner_upload


class Command(BaseCommand):
    help = "Requeue confirmed failed notification attempts; uncertain deliveries are never retried automatically."

    def handle(self, **_):
        if not (settings.SCHOOLS_PORTAL_ENABLED and settings.SCHOOLS_PORTAL_EMAIL_ENABLED):
            raise CommandError("School portal email is disabled.")
        jobs = list(
            UploadJob.objects.filter(notifications__status=NotificationLog.Status.FAILED)
            .values_list("pk", flat=True)
            .order_by("pk")
            .distinct()[:200]
        )
        for job in jobs:
            notify_learner_upload.delay(str(job), only_failed=True)
        self.stdout.write(f"Queued {len(jobs)} job(s) for a retry check.")
