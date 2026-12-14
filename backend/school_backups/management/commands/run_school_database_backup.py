from django.core.management.base import BaseCommand, CommandError

from school_backups.service import BackupError, nightly_backup


class Command(BaseCommand):
    help = (
        "Create the protected backup for the current South African date, if approved."
    )

    def handle(self, *args, **options):
        try:
            ran = nightly_backup()
        except BackupError as exc:
            raise CommandError(f"School backup did not complete: {exc}") from None
        self.stdout.write(
            "Backup verified and logged."
            if ran
            else "Backup already completed or is running."
        )
