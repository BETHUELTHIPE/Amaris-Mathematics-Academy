"""Independent recruitment administrator outbox; never attach private qualifications."""

from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.validators import validate_email
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from content.models import TutorApplication
from content.services.official_letterhead import official_letterhead_email


def _authorized_recipients(application):
    recipients = sorted(
        {address.strip().lower() for address in settings.TUTOR_APPLICATION_ADMIN_EMAILS if address.strip()}
    )
    if not recipients:
        raise ValueError("Recruitment administrator mailbox is not configured.")
    for address in recipients:
        validate_email(address)
        if address == application.email.strip().lower():
            raise ValueError("Applicant and recruitment recipient must be separate.")
        users = list(get_user_model().objects.filter(email__iexact=address, is_active=True, is_staff=True)[:2])
        if len(users) != 1 or not (
            users[0].has_perm("content.view_tutorapplication") or users[0].has_perm("content.change_tutorapplication")
        ):
            raise ValueError("Recruitment administrator mailbox is not authorized.")
    return recipients


def _review_url(application):
    base = settings.TUTOR_APPLICATION_ADMIN_BASE_URL
    parsed = urlsplit(base)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or parsed.hostname.endswith(".onrender.com")
    ):
        raise ValueError("A dedicated HTTPS Django Admin origin is required.")
    return base.rstrip("/") + reverse("admin:content_tutorapplication_change", args=[application.pk])


def deliver_admin_notice(application_id=None):
    """Return True when accepted by SMTP, False on retry, None when nothing is due."""
    with transaction.atomic():
        pending = TutorApplication.objects.select_for_update(skip_locked=True).filter(
            admin_notice_sent_at__isnull=True,
            admin_notice_next_attempt_at__lte=timezone.now(),
        )
        if application_id is not None:
            pending = pending.filter(pk=application_id)
        application = pending.order_by("admin_notice_next_attempt_at", "pk").first()
        if application is None:
            return None
        application.admin_notice_attempts += 1
        try:
            recipients = _authorized_recipients(application)
            review = _review_url(application)
            # Recipients were verified against Django recruitment permissions.
            # Never include storage paths, raw qualification contents or signed storage URLs.
            documents = (
                "\n".join(
                    f"- {doc.get_category_display()}: {doc.original_name} ({doc.size_bytes} bytes)"
                    for doc in application.documents.order_by("category", "pk")
                )
                or "No documents recorded."
            )
            body = (
                f"A new Amaris tutor application requires recruitment review.\n\n"
                f"Application reference: {application.reference}\n"
                f"Applicant: {application.full_name}\nVerified email: {application.email}\n"
                f"Phone: {application.phone}\nLocation: {application.location}\n"
                f"Qualification: {application.qualification}\nInstitution: {application.institution}\n"
                f"Subjects: {application.subjects}\nProgrammes: {', '.join(application.programmes)}\n"
                f"Levels: {application.levels}\nExperience: {application.experience_years} years\n"
                f"Teaching experience: {application.teaching_experience}\n"
                f"Availability: {application.availability}\nMotivation: {application.motivation}\n\n"
                f"Private document metadata:\n{documents}\n\n"
                f"Review in Django Admin (authorized staff sign-in required): {review}\n\n"
                "Confidential recruitment information. Do not forward. Qualification files remain private "
                "and are available only through the permission-protected review page."
            )
            message = official_letterhead_email(
                subject=f"New Amaris tutor application — {application.reference}",
                heading="New tutor application",
                body_lines=body.splitlines(),
                reference=application.reference,
                to=[],
                bcc=recipients,
            )
            if message.send(fail_silently=False) != 1:
                raise OSError("Mail backend did not accept recruitment notice.")
        except Exception as exc:
            application.admin_notice_error = type(exc).__name__[:120]
            application.admin_notice_next_attempt_at = timezone.now() + timedelta(
                seconds=min(3600, 60 * 2 ** min(application.admin_notice_attempts, 6))
            )
        else:
            application.admin_notice_sent_at = timezone.now()
            application.admin_notice_error = ""
        application.save(
            update_fields=[
                "admin_notice_attempts",
                "admin_notice_next_attempt_at",
                "admin_notice_error",
                "admin_notice_sent_at",
            ]
        )
        return application.admin_notice_sent_at is not None
