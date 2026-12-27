"""Send learners the emails their schools asked for, and give each school its tutors."""

from celery import shared_task

from content.services.school_tutors import assign_tutors
from content.services.school_uploads import send_waiting_emails


@shared_task(ignore_result=True)
def deliver_school_emails():
    return send_waiting_emails()


@shared_task(ignore_result=True)
def assign_school_tutors():
    assign_tutors()
