from django.core.management.base import BaseCommand, CommandError

from school_portal.models import LearnerSetupAdminNotice
from school_portal.setup_admin_alerts import alerts_enabled, enqueue_notice


class Command(BaseCommand):
    help = "Queue unsent school setup admin alerts. Never replay uncertain SMTP submissions."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50)

    def handle(self, *args, **options):
        if not alerts_enabled():
            raise CommandError("Staging school setup admin alerts are not enabled.")
        if not 1 <= options["limit"] <= 500:
            raise CommandError("Limit must be between 1 and 500.")
        notices = list(
            LearnerSetupAdminNotice.objects.filter(status__in=("PENDING", "FAILED"))
            .order_by("created_at", "pk")
            .values_list("pk", flat=True)[: options["limit"]]
        )
        for pk in notices:
            enqueue_notice(pk)
        self.stdout.write(f"Requested dispatch for {len(notices)} pending or definitively unsent alerts.")
