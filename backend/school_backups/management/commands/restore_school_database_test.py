from datetime import date

from django.core.management.base import BaseCommand, CommandError

from school_backups.restore import rehearsed_restore
from school_backups.service import BackupError


class Command(BaseCommand):
    help = (
        "Restore a verified archive into a newly initialized local test cluster only."
    )

    def add_arguments(self, parser):
        source = parser.add_mutually_exclusive_group(required=True)
        source.add_argument("--date", type=date.fromisoformat)
        source.add_argument("--latest", action="store_true")
        parser.add_argument("--confirm-disposable", action="store_true", required=True)

    def handle(self, *args, **options):
        try:
            ran = rehearsed_restore(options["date"])
        except BackupError as exc:
            raise CommandError(
                f"School restore rehearsal did not complete: {exc}"
            ) from None
        self.stdout.write(
            "Disposable test restore verified and logged."
            if ran
            else "Restore already completed or is running."
        )
