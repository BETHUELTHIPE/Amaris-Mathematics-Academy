"""Explicit recovery for already queued, eligible correction-ready notices."""

from django.core.management.base import BaseCommand, CommandError

from content.math_correction_notifications import drain_correction_ready_notices


class Command(BaseCommand):
    help = "Drain eligible AI Tutor readiness notices through the configured mail backend."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=25)
        parser.add_argument("--confirm-delivery", action="store_true")

    def handle(self, *args, **options):
        if not options["confirm_delivery"]:
            raise CommandError("This command can send queued mail; use --confirm-delivery.")
        self.stdout.write(f"SMTP accepted: {drain_correction_ready_notices(limit=options['limit'])}")
