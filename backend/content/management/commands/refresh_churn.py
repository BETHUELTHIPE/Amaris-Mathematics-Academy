from django.core.management.base import BaseCommand

from content.services.churn import refresh_churn_snapshot


class Command(BaseCommand):
    help = "Create the current six-hour retention report for Django Admin."

    def handle(self, *args, **options):
        snapshot, created = refresh_churn_snapshot()
        state = "created" if created else "already available"
        self.stdout.write(f"Churn snapshot {state} for {snapshot.window_start.isoformat()}")
