"""Private admin alerts for successful school learner setup, not link previews."""

import logging
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .models import LearnerSetupAdminNotice

logger = logging.getLogger(__name__)
ADMIN_GROUP = "Upload alerts"
SUBJECT = "Amaris school learner setup completed"


def alerts_enabled():
    return (
        settings.SCHOOLS_PORTAL_ENABLED
        and settings.SCHOOLS_DEPLOYMENT_ENV == "staging"
        and settings.SCHOOLS_SETUP_LINKS_ENABLED
        and settings.SCHOOLS_PORTAL_EMAIL_ENABLED
        and settings.SCHOOLS_SETUP_ADMIN_ALERTS_ENABLED
    )


def _eligible_admins():
    return (
        get_user_model()
        .objects.filter(is_active=True, is_staff=True, is_superuser=True, groups__name=ADMIN_GROUP)
        .exclude(email="")
    )


def enqueue_notice(pk):
    from .tasks import deliver_setup_admin_alert

    try:
        deliver_setup_admin_alert.apply_async(args=[pk], retry=False)
    except Exception:
        # Keep the persisted pending notice. A broker failure must not undo password setup.
        logger.warning("School setup admin alert remains queued for dispatch.")


def record_admin_alerts(invite):
    if not alerts_enabled() or not invite.consumed_at:
        return
    seen = set()
    for admin in _eligible_admins().only("email").order_by("pk"):
        address = admin.email.strip()
        try:
            validate_email(address)
        except ValidationError:
            continue
        normalized = address.casefold()
        if normalized in seen:
            continue
        seen.add(normalized)
        notice, created = LearnerSetupAdminNotice.objects.get_or_create(
            invite=invite, admin=admin, defaults={"recipient_email": address}
        )
        if created:
            transaction.on_commit(lambda pk=notice.pk: enqueue_notice(pk))


def _admin_url(learner_id):
    origin = settings.SCHOOLS_PORTAL_ORIGIN.rstrip("/")
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        return ""
    return origin + reverse("admin:school_portal_learnerenrollment_change", args=[learner_id])


def send_admin_alert(pk):
    if not alerts_enabled():
        return False
    with transaction.atomic():
        notice = (
            LearnerSetupAdminNotice.objects.select_for_update(of=("self",))
            .select_related("invite")
            .filter(pk=pk)
            .first()
        )
        if (
            not notice
            or not notice.invite.consumed_at
            or notice.status not in (LearnerSetupAdminNotice.Status.PENDING, LearnerSetupAdminNotice.Status.FAILED)
        ):
            return False
        if not _eligible_admins().filter(pk=notice.admin_id, email__iexact=notice.recipient_email).exists():
            notice.status = LearnerSetupAdminNotice.Status.CANCELLED
            notice.save(update_fields=("status",))
            return False
        url = _admin_url(notice.invite.learner_id)
        if not url:
            return False
        context = {"used_at": timezone.localtime(notice.invite.consumed_at), "admin_url": url}
        plain = (
            "Amaris Mathematics Academy\n\n"
            "A school learner account was set up using its one-time link.\n"
            f"Setup completed: {context['used_at']:%d %B %Y, %H:%M %Z}.\n\n"
            f"Review the individual record in Django Admin: {url}"
        )
        delivery = EmailMultiAlternatives(SUBJECT, plain, settings.DEFAULT_FROM_EMAIL, [notice.recipient_email])
        delivery.attach_alternative(render_to_string("school_portal/setup_admin_alert.html", context), "text/html")
        notice.status = LearnerSetupAdminNotice.Status.SENDING
        notice.save(update_fields=("status",))
    try:
        accepted = delivery.send(fail_silently=False)
    except Exception:
        # SMTP exceptions can mean the message was accepted before the connection dropped.
        # Do not replay an uncertain send automatically.
        return False
    notice.status = LearnerSetupAdminNotice.Status.SENT if accepted == 1 else LearnerSetupAdminNotice.Status.FAILED
    notice.smtp_accepted_at = timezone.now() if accepted == 1 else None
    notice.save(update_fields=("status", "smtp_accepted_at"))
    return accepted == 1
