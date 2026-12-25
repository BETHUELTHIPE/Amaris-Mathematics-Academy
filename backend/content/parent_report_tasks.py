"""Ask parents for their agreement, and send the reports every two weeks."""

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from content.services.parent_contacts import ask_parents, reports_enabled
from content.services.progress_reports import create_due_reports, forget_old_activity, ready_to_send, send_report
from content.student_pages import forget_old_pages


@shared_task(ignore_result=True)
def deliver_parent_reports():
    """Runs every few minutes, so reports missed while the servers were off go out when they return.

    One address that fails does not hold up the other parents; it is tried again on the next run.
    """
    forget_old_activity()
    forget_old_pages()
    if not reports_enabled():
        return 0
    ask_parents()
    create_due_reports()
    waiting = ready_to_send()
    sent = 0
    failure = None
    for report_id in list(waiting.order_by("period_start", "pk").values_list("pk", flat=True)):
        with transaction.atomic():
            report = (
                waiting.select_for_update(of=("self",), skip_locked=True)
                .select_related("student__parent_contact")
                .filter(pk=report_id)
                .first()
            )
            if report is None:
                continue
            contact = report.student.parent_contact
            try:
                send_report(report, contact)
            except OSError as exc:
                failure = failure or exc
                report.last_error = type(exc).__name__
            else:
                report.emailed_to = contact.email
                report.emailed_at = timezone.now()
                report.last_error = ""
                sent += 1
            report.save(update_fields=["emailed_to", "emailed_at", "last_error", "updated_at"])
    if failure is not None:
        raise failure
    return sent
