from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse

from amaris_cms.email_letterhead import send_mail

from .models import NotificationLog, UploadJob


def _url(path):
    return settings.SCHOOLS_PORTAL_ORIGIN.rstrip("/") + path


def recipients(job):
    admins = get_user_model().objects.filter(is_active=True, is_staff=True, groups__name="Upload alerts")
    school = set(job.school.members.filter(active=True, verified_at__isnull=False).values_list("email", flat=True))
    if job.uploaded_by.email and (
        job.on_behalf
        or job.uploaded_by.schoolmember_set.filter(
            school=job.school, active=True, verified_at__isnull=False, email__iexact=job.uploaded_by.email
        ).exists()
    ):
        school.add(job.uploaded_by.email)
    return {"admin": {u.email for u in admins if u.email}, "school": school}


def message(job, audience):
    success = job.status == UploadJob.Status.SUCCEEDED
    subject = "Amaris learner upload processed" if success else "Amaris learner upload needs attention"
    if audience == "admin":
        body = (
            f"School: {job.school.name}\nIdentifier: {job.school.identifier}\n"
            f"Province: {job.school.get_province_display()}\n"
            f"Sector: {job.school.get_sector_display()} / {job.school.get_exam_body_display()}\n"
            f"Uploaded by: {job.uploaded_by.get_username()}\n"
            f"Stored filename: {job.original_key.rsplit('/', 1)[-1] or 'not stored'}\n"
            f"Rows: {job.total_rows}; created: {job.created_count}; rejected: {job.rejected_count}.\n"
            f"Upload job: {_url(reverse('admin:school_portal_uploadjob_change', args=[job.pk]))}"
        )
    elif success:
        body = (
            f"Learners created: {job.created_count}. Rejected: {job.rejected_count}.\n"
            "Setup links, when enabled, are sent separately. Payment may still be required before learner sign-in."
        )
    else:
        body = (
            "No learners were added. "
            + (
                "The original file is held privately for reviewing the error."
                if job.original_key
                else "The original file could not be saved."
            )
            + "\n"
            + "\n".join(f"Row {i['row']}: {i['code']}" for i in job.errors)
            + f"\nRe-upload: {_url(reverse('school_portal:dashboard', args=[job.school_id]))}"
        )
    if audience == "school" and job.on_behalf:
        body = "An Amaris administrator uploaded this file for your school.\n\n" + body
    return subject, body


def send_upload_notifications(job, *, only_failed=False):
    if not settings.SCHOOLS_PORTAL_EMAIL_ENABLED or job.status not in {
        UploadJob.Status.SUCCEEDED,
        UploadJob.Status.FAILED,
    }:
        return
    for audience, addresses in recipients(job).items():
        for address in addresses:
            with transaction.atomic():
                locked = UploadJob.objects.select_for_update().get(pk=job.pk)
                previous = (
                    locked.notifications.filter(audience=audience, address__iexact=address).order_by("-pk").first()
                )
                if previous and previous.status != NotificationLog.Status.FAILED:
                    continue
                if only_failed and not previous:
                    continue
                attempt = NotificationLog.objects.create(
                    job=job, audience=audience, address=address, status=NotificationLog.Status.SENDING
                )
            subject, body = message(job, audience)
            try:
                # A raised provider error can be ambiguous; leave SENDING for operator review.
                delivery = send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [address], fail_silently=False)
            except Exception:
                continue
            attempt.status = NotificationLog.Status.SENT if delivery == 1 else NotificationLog.Status.FAILED
            attempt.save(update_fields=("status",))
