from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from school_portal.report_tasks import generate_weekly_activity_report
from school_portal.report_workbooks import LOCAL, weekly_period
from school_portal.weekly_reports import ReportUnavailable, report_storage


class Command(BaseCommand):
    help = "Queue one completed weekly school report. Enabled staging or governed Cape Town only."

    def add_arguments(self, parser):
        parser.add_argument("--friday", type=date.fromisoformat)

    def handle(self, *args, **options):
        try:
            report_storage(allow_synthetic_sink=True)
            end = weekly_period(timezone.now(), friday=options["friday"])[1]
        except (ValueError, ReportUnavailable) as exc:
            raise CommandError(str(exc)) from None
        generate_weekly_activity_report.apply_async(args=[end.astimezone(LOCAL).date().isoformat()], retry=False)
        self.stdout.write("Queued the school weekly report.")
