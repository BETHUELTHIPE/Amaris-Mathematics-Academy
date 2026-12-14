from celery import shared_task
from django.conf import settings

from .models import UploadJob
from .notifications import send_upload_notifications
from .uploads import process


@shared_task(name="school_portal.process_learner_upload", ignore_result=True)
def process_learner_upload(job_id):
    if settings.SCHOOLS_PORTAL_ENABLED and settings.SCHOOLS_DEPLOYMENT_ENV == "staging":
        job = process(job_id)
        send_upload_notifications(job)


@shared_task(name="school_portal.notify_learner_upload", ignore_result=True)
def notify_learner_upload(job_id, *, only_failed=False):
    if settings.SCHOOLS_PORTAL_ENABLED and settings.SCHOOLS_DEPLOYMENT_ENV == "staging":
        send_upload_notifications(
            UploadJob.objects.select_related("school", "uploaded_by").get(pk=job_id), only_failed=only_failed
        )
