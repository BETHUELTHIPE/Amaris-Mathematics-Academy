"""Run on a private, explicitly configured report worker and queue."""

from datetime import date
from math import ceil

from celery import shared_task
from django.utils import timezone

from .report_workbooks import LOCAL
from .reports_models import ReportRun
from .weekly_reports import dispatch_report_notices, generate_weekly_report


@shared_task(
    bind=True,
    name="school_portal.generate_weekly_activity_report",
    queue="school_reports",
    ignore_result=True,
    max_retries=3,
)
def generate_weekly_activity_report(self, friday=None):
    day = date.fromisoformat(friday) if friday else None
    run = generate_weekly_report(friday=day)
    if run.status == ReportRun.Status.FAILED and run.next_retry_at:
        next_attempt = ceil((run.next_retry_at - timezone.now()).total_seconds())
        raise self.retry(args=(run.period_end.astimezone(LOCAL).date().isoformat(),), countdown=max(next_attempt, 1))
    dispatch_report_notices(run)
