"""Send learners the emails their schools asked for."""

from celery import shared_task

from content.services.school_uploads import send_waiting_emails


@shared_task(ignore_result=True)
def deliver_school_emails():
    return send_waiting_emails()
