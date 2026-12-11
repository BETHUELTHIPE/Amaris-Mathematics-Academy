"""Schedule and deliver matching student and academy retention messages."""

import logging
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from content.churn_models import ChurnAssessment, ChurnSnapshot, StudentChurnFollowup
from content.models import SiteSettings, StudentRecord

from .churn import REFRESH_HOURS
from .official_letterhead import official_letterhead_email, public_site_url

logger = logging.getLogger(__name__)
FOLLOWUP_INTERVAL = timedelta(weeks=2)
PREFERENCES_SALT = "amaris.student-churn-email-preferences"


def _fresh_snapshot():
    now = timezone.now()
    return (
        ChurnSnapshot.objects.filter(captured_at__range=(now - timedelta(hours=REFRESH_HOURS + 2), now))
        .order_by("-captured_at")
        .first()
    )


def _pending_or_not_due(review_horizon):
    return StudentChurnFollowup.objects.filter(
        Q(closed_at__isnull=True, student_sent_at__isnull=True)
        | Q(student_sent_at__gte=review_horizon - FOLLOWUP_INTERVAL)
    )


def _message(student, flags, site, origin, admin):
    name = " ".join(student.first_name.split()) or "there"
    if {"payment_review", "checkout", "video"}.intersection(flags):
        support = (
            "If there’s an issue with a payment, booking, or video you requested, reply and tell us what happened. "
            "We’ll help you check the status and work out the next step."
        )
    elif "missed" in flags:
        support = (
            "If making time for lessons has been difficult, tell us when you’re usually free. We can help you find "
            "a suitable session or explore a lesson video you can watch at your own pace."
        )
    else:
        support = (
            "You can pick up a course in your student dashboard. If you’d like more support with a specific topic, "
            "we can help you choose a one-to-one lesson or a video you can watch at your own pace."
        )
    token = signing.dumps(str(student.supabase_user_id), salt=PREFERENCES_SALT)
    preferences = reverse("student-churn-email-preferences", args=[token])
    email = official_letterhead_email(
        subject="Ready to take your next step in maths? We’re here to help",
        heading="Let’s find a way to keep you learning",
        body_lines=[
            f"Hi {name},",
            "Getting back into maths can start with one small step, whether that’s revisiting a topic or working "
            "through a question you’ve been putting off. We’d like to help you find a pace that works for you.",
            support,
            "Reply with the topic you’re working on, a goal you have in mind, or anything that’s getting in the way. "
            "Our team can suggest a practical next step that fits your time and budget.",
            "Best wishes,",
            "The Amaris Mathematics Academy team",
        ],
        site=site,
        to=[student.email],
        reply_to=[admin],
        links=(
            ("Open your student dashboard", f"{origin}/dashboard"),
            ("Stop receiving these learning check-ins", f"{origin}{preferences}"),
        ),
    )
    return {
        "subject": email.subject,
        "text": email.body,
        "html": email.alternatives[0].content,
        "student": student.email,
        "admin": admin,
    }


def queue_student_churn_followups() -> int:
    if not settings.AMARIS_CHURN_FOLLOWUPS_ENABLED:
        return 0
    admin = settings.AMARIS_CHURN_FOLLOWUP_ADMIN_EMAIL
    origin = public_site_url()
    try:
        validate_email(admin)
    except ValidationError:
        raise ValueError("Configure a valid student follow-up admin mailbox.") from None
    if not origin:
        raise ValueError("Configure the academy’s public HTTPS URL for student follow-ups.")
    snapshot = _fresh_snapshot()
    if snapshot is None:
        logger.warning("Student churn follow-ups are waiting for a fresh snapshot.")
        return 0

    now = timezone.now()
    # Queue through the next daily review. The worker waits for the full 14 days
    # since actual delivery, including any delay in the previous mailing.
    review_horizon = now + timedelta(days=1)
    candidates = (
        snapshot.assessments.filter(
            band=ChurnAssessment.Band.HIGH, student__is_active=True, student__churn_followups_opted_out=False
        )
        .filter(~Exists(_pending_or_not_due(review_horizon).filter(student_id=OuterRef("student_id"))))
        .values_list("student_id", "signals")
    )
    site = SiteSettings.objects.first() or SiteSettings()
    queued = 0
    for student_id, flags in candidates.iterator(chunk_size=150):
        with transaction.atomic():
            student = (
                StudentRecord.objects.select_for_update()
                .filter(pk=student_id, is_active=True, churn_followups_opted_out=False)
                .first()
            )
            if student is None or _pending_or_not_due(review_horizon).filter(student=student).exists():
                continue
            try:
                validate_email(student.email)
            except ValidationError:
                continue
            last_sent = (
                student.churn_followups.filter(student_sent_at__isnull=False)
                .order_by("-student_sent_at")
                .values_list("student_sent_at", flat=True)
                .first()
            )
            deliver_after = max(now, last_sent + FOLLOWUP_INTERVAL) if last_sent else now
            StudentChurnFollowup.objects.create(
                student=student, deliver_after=deliver_after, message=_message(student, flags, site, origin, admin)
            )
            queued += 1
    return queued


def _close(followup, now):
    followup.closed_at = now
    followup.message = {}
    followup.save(update_fields=["closed_at", "message"])


def _deliver_role(student_id, followup_id, role):
    with transaction.atomic():
        student = StudentRecord.objects.select_for_update().filter(pk=student_id).first()
        followup = StudentChurnFollowup.objects.filter(pk=followup_id, closed_at__isnull=True).first()
        if student is None or followup is None:
            return False
        marker = f"{role}_sent_at"
        if getattr(followup, marker) or (role == "admin" and not followup.student_sent_at):
            return False
        payload = followup.message
        now = timezone.now()
        if role == "student":
            if not student.is_active or student.churn_followups_opted_out or student.email != payload["student"]:
                _close(followup, now)
                return False
            snapshot = _fresh_snapshot()
            if snapshot is None:
                return False
            if not snapshot.assessments.filter(student=student, band=ChurnAssessment.Band.HIGH).exists():
                _close(followup, now)
                return False
        message = EmailMultiAlternatives(
            subject=payload["subject"],
            body=payload["text"],
            to=[payload[role]],
            reply_to=[payload["admin"]],
            # Preserve the addressee on the admin's copy without resending to the student.
            headers={"To": payload["student"]},
        )
        message.attach_alternative(payload["html"], "text/html")
        if message.send(fail_silently=False) != 1:
            raise OSError("The mail provider did not accept a student follow-up copy.")
        sent_at = timezone.now()
        setattr(followup, marker, sent_at)
        fields = [marker]
        if payload["student"].casefold() == payload["admin"].casefold():
            followup.admin_sent_at = sent_at
            fields.append("admin_sent_at")
        followup.save(update_fields=fields)
        if followup.student_sent_at and followup.admin_sent_at:
            _close(followup, sent_at)
        return True


def deliver_student_churn_followups() -> int:
    if not settings.AMARIS_CHURN_FOLLOWUPS_ENABLED:
        return 0
    delivered = 0
    pending = StudentChurnFollowup.objects.filter(closed_at__isnull=True, deliver_after__lte=timezone.now()).order_by(
        F("last_attempt_at").asc(nulls_first=True), "created_at", "pk"
    )
    for followup_id, student_id in pending.values_list("pk", "student_id")[:25]:
        StudentChurnFollowup.objects.filter(pk=followup_id, closed_at__isnull=True).update(
            last_attempt_at=timezone.now()
        )
        for role in ("student", "admin"):
            try:
                delivered += _deliver_role(student_id, followup_id, role)
            except OSError:
                logger.warning("Student follow-up copy will be retried. followup=%s role=%s", followup_id, role)
                break
    return delivered
