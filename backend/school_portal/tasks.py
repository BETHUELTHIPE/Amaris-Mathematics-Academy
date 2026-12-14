from celery import shared_task
from django.conf import settings

from .learner_setup import enabled, send_setup_invite
from .models import LearnerEnrollment, UploadJob
from .notifications import send_upload_notifications
from .setup_admin_alerts import send_admin_alert
from .uploads import process

SCHOOL_UPLOAD_QUEUE = "school_uploads"


@shared_task(name="school_portal.process_learner_upload", ignore_result=True, queue=SCHOOL_UPLOAD_QUEUE)
def process_learner_upload(job_id):
    if settings.SCHOOLS_PORTAL_ENABLED and settings.SCHOOLS_DEPLOYMENT_ENV == "staging":
        job = process(job_id)
        send_upload_notifications(job)
        if enabled() and settings.SCHOOLS_PORTAL_EMAIL_ENABLED and job.status == UploadJob.Status.SUCCEEDED:
            for learner_id in (
                LearnerEnrollment.objects.filter(
                    upload=job,
                    account__isnull=True,
                    setup_invites__isnull=True,
                )
                .values_list("pk", flat=True)
                .iterator()
            ):
                deliver_learner_setup.delay(str(learner_id))


@shared_task(name="school_portal.notify_learner_upload", ignore_result=True, queue=SCHOOL_UPLOAD_QUEUE)
def notify_learner_upload(job_id, *, only_failed=False):
    if settings.SCHOOLS_PORTAL_ENABLED and settings.SCHOOLS_DEPLOYMENT_ENV == "staging":
        send_upload_notifications(
            UploadJob.objects.select_related("school", "uploaded_by").get(pk=job_id), only_failed=only_failed
        )


@shared_task(name="school_portal.deliver_learner_setup", ignore_result=True, queue=SCHOOL_UPLOAD_QUEUE)
def deliver_learner_setup(learner_id, *, reissue=False):
    send_setup_invite(learner_id, reissue=reissue)


@shared_task(name="school_portal.deliver_setup_admin_alert", ignore_result=True, queue=SCHOOL_UPLOAD_QUEUE)
def deliver_setup_admin_alert(notice_id):
    send_admin_alert(notice_id)


from . import report_tasks  # noqa: E402,F401
