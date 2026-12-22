"""Notify authorized audiences after a privately stored correction passes verification.

No recipient addresses, marks, student text, or signed video URLs enter the
outbox or task messages. SMTP cannot guarantee exactly-once delivery. A claim
is committed before contacting SMTP: only a known pre-delivery failure can
be retried automatically; an ambiguous delivery requires operator review.
"""

import logging
import re
from datetime import timedelta
from smtplib import SMTPConnectError, SMTPRecipientsRefused
from urllib.parse import urlsplit

from celery import shared_task
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .math_activity_models import MathTutorActivity
from .math_activity_review import mark_on_hold
from .math_correction_notification_models import MathCorrectionReadyNotice as Notice
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_guardians import guardian_recipient
from .math_tutor_views import paid_access
from .models import StudentRecord
from .services.official_letterhead import official_letterhead_email

logger = logging.getLogger(__name__)
_MAX_AGE = timedelta(hours=48)
_MAX_ATTEMPTS = 3
_CLAIM_STALE_AFTER = timedelta(minutes=15)
_RETRY_DELAYS = (30, 120)


def _origin():
    value = getattr(settings, "AMARIS_MATH_CLASSROOM_ORIGIN", "").rstrip("/")
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and parsed.port in (None, 443)
            and not any((parsed.path, parsed.username, parsed.password, parsed.query, parsed.fragment))
            and not any(c.isspace() or c in "\\%" for c in value)
        ):
            return value
    except ValueError:
        pass
    return ""


def _enabled():
    return getattr(settings, "AMARIS_MATH_CORRECTION_READY_EMAILS_ENABLED", False)


def _email(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    try:
        validate_email(value)
    except ValidationError:
        return ""
    return value


def _recipient(student, audience):
    if audience == Notice.Audience.STUDENT:
        address = _email(student.email)
        return address, None, "" if address else "student_address_unavailable"
    if audience == Notice.Audience.GUARDIAN:
        guardian = guardian_recipient(student.pk, correction_notice=True)
        address = _email(guardian.email) if guardian else ""
        return (
            address,
            guardian.authorization_id if guardian and address else None,
            "" if address else "guardian_not_authorized",
        )
    if audience == Notice.Audience.ADMIN:
        address = _email(getattr(settings, "AMARIS_MATH_CORRECTION_ADMIN_EMAIL", ""))
        return address, None, "" if address else "admin_address_not_configured"
    return "", None, "unsupported_audience"


def _fingerprint(address):
    return salted_hmac(
        "amaris.math.correction.ready.recipient.v1",
        address.casefold(),
        algorithm="sha256",
    ).hexdigest()


def _ready(asset):
    if asset is None or asset.status != Asset.Status.READY or asset.kind != Asset.Kind.LESSON:
        return False
    generation = asset.generation
    if (
        not generation
        or getattr(generation, "stage", "") != "ready"
        or not getattr(generation, "verified_at", None)
        or not re.fullmatch(r"[0-9a-f]{64}", getattr(generation, "verification_digest", "") or "")
    ):
        return False
    activity = generation.activity
    student = asset.student
    return bool(
        activity
        and student.is_active
        and generation.student_id == activity.student_id == student.pk
        and activity.status == MathTutorActivity.Status.FINAL
        and activity.marked_at
        and asset.source_id
        and asset.source_id == activity.photo_id
        and asset.source.student_id == student.pk
        and asset.source.kind == Asset.Kind.SOURCE
        and asset.source.status == Asset.Status.READY
        and not mark_on_hold(activity)
        and paid_access(student)
    )


def _asset(asset_id):
    return (
        Asset.objects.select_related(
            "student",
            "source",
            "generation__activity__mark_review",
        )
        .filter(pk=asset_id)
        .first()
    )


def _submit(asset_id, countdown=0):
    try:
        deliver_correction_ready_notices.apply_async(
            kwargs={"asset_id": str(asset_id)},
            countdown=countdown,
            queue="notifications",
            retry=False,
        )
    except Exception as exc:
        # The durable outbox is still drainable. Do not log addresses, payloads,
        # broker configuration, or exception text with live connection data.
        logger.warning("Correction ready dispatch remains queued (%s)", type(exc).__name__)


@transaction.atomic
def enqueue_verified_correction(asset_id):
    """Call only in the trusted verified renderer's atomic READY transition."""
    if not _enabled() or not _origin():
        return 0
    asset = _asset(asset_id)
    if not _ready(asset):
        return 0
    queued = 0
    seen = set()
    now = timezone.now()
    for audience in (Notice.Audience.STUDENT, Notice.Audience.GUARDIAN, Notice.Audience.ADMIN):
        address, guardian_id, reason = _recipient(asset.student, audience)
        pd = _fingerprint(address) if address else ""
        if pd and pd in seen:
            address, reason = "", "duplicate_mailbox"
        if pd:
            seen.add(pd)
        _, created = Notice.objects.get_or_create(
            asset=asset,
            audience=audience,
            defaults={
                "state": Notice.State.PENDING if address else Notice.State.WITHHELD,
                "recipient_fingerprint": pd if address else "",
                "guardian_authorization_id": guardian_id if address else None,
                "reason": reason,
                "available_at": now,
            },
        )
        queued += int(created and bool(address))
    if queued:
        transaction.on_commit(lambda: _submit(asset_id))
    return queued


def _message(row, address, origin):
    if row.audience == Notice.Audience.STUDENT:
        heading = "Your Amaris correction video is ready"
        lines = [
            "Your checked correction video is ready in your private AI Tutor dashboard.",
            f"Sign in: {origin}/dashboard/ai-math-tutor",
        ]
    elif row.audience == Notice.Audience.GUARDIAN:
        heading = "An Amaris learning update is ready"
        lines = [
            "A private correction video is available to the learner. The learner can sign in to Amaris to watch it.",
            "For privacy, this message does not contain the activity, marks, or a link to the video.",
        ]
    else:
        heading = "An Amaris AI Tutor correction video is ready"
        lines = [
            "A correction video passed the classroom verification checks and is available to its learner.",
            f"Sign into Django Admin: {origin}/admin/",
        ]
    message = official_letterhead_email(subject=heading, heading=heading, body_lines=lines, to=[address])
    message.extra_headers["Message-ID"] = f"<{row.pk}@{urlsplit(origin).hostname}>"
    return message


def _withhold(row, reason):
    row.state, row.reason = Notice.State.WITHHELD, reason
    row.save(update_fields=("state", "reason"))


def _claim(pk, now):
    with transaction.atomic():
        row = (
            Notice.objects.select_for_update(of=("self",), skip_locked=True)
            .filter(
                pk=pk,
                state=Notice.State.PENDING,
                available_at__lte=now,
            )
            .first()
        )
        if row is None:
            return False
        if row.created_at < now - _MAX_AGE:
            _withhold(row, "notice_expired")
            return False
        row.state, row.claim_at, row.reason = Notice.State.CLAIMED, now, ""
        row.attempts += 1
        row.save(update_fields=("state", "claim_at", "reason", "attempts"))
        return True


def _deliver(pk, origin):
    with transaction.atomic():
        target = (
            Notice.objects.filter(pk=pk, state=Notice.State.CLAIMED)
            .values_list(
                "asset_id",
                "asset__student_id",
                "asset__generation__activity_id",
            )
            .first()
        )
        if target is None:
            return False
        asset_id, student_id, activity_id = target
        # Guardian nomination and revocation both lock StudentRecord. Close
        # the authorization-to-SMTP race without keeping addresses in the DB.
        # Match the renderer's student/activity-before-asset ordering.
        StudentRecord.objects.select_for_update().only("pk").get(pk=student_id)
        if activity_id:
            MathTutorActivity.objects.select_for_update().only("pk").get(pk=activity_id)
        row = Notice.objects.select_for_update().filter(pk=pk, state=Notice.State.CLAIMED).first()
        if row is None:
            return False
        asset = _asset(asset_id)
        if not _enabled() or not _ready(asset):
            _withhold(row, "correction_not_eligible")
            return False
        address, guardian_id, reason = _recipient(asset.student, row.audience)
        if not address or guardian_id != row.guardian_authorization_id:
            _withhold(row, reason or "guardian_authorization_changed")
            return False
        if not constant_time_compare(_fingerprint(address), row.recipient_fingerprint):
            _withhold(row, "recipient_changed")
            return False
        message = _message(row, address, origin)
        try:
            result = message.send(fail_silently=False)
        except SMTPConnectError:
            # A connection was explicitly refused before any recipient/data.
            if row.attempts < _MAX_ATTEMPTS:
                delay = _RETRY_DELAYS[row.attempts - 1]
                row.state, row.reason = Notice.State.PENDING, "connect_retry"
                row.available_at = timezone.now() + timedelta(seconds=delay)
                row.claim_at = None
                row.save(update_fields=("state", "reason", "available_at", "claim_at"))
                transaction.on_commit(lambda: _submit(row.asset_id, countdown=delay))
                return False
            _withhold(row, "connect_retries_exhausted")
            return False
        except SMTPRecipientsRefused:
            _withhold(row, "recipient_refused")
            return False
        except Exception:
            result = None  # The server may already have accepted the message.
        if result != 1:
            row.state, row.reason = Notice.State.UNCERTAIN, "smtp_acceptance_unknown"
            row.save(update_fields=("state", "reason"))
            return False
        row.state, row.sent_at = Notice.State.SENT, timezone.now()
        row.save(update_fields=("state", "sent_at"))
        return True


def drain_correction_ready_notices(*, asset_id=None, limit=25):
    """Dispatch one bounded batch; safe to re-run or invoke on broker recovery."""
    origin = _origin()
    if not _enabled() or not origin:
        return 0
    now = timezone.now()
    candidates = Notice.objects.all()
    if asset_id is not None:
        candidates = candidates.filter(asset_id=asset_id)
    candidates.filter(state=Notice.State.CLAIMED, claim_at__lt=now - _CLAIM_STALE_AFTER).update(
        state=Notice.State.UNCERTAIN,
        reason="worker_claim_expired",
    )
    ids = list(
        candidates.filter(state=Notice.State.PENDING, available_at__lte=now)
        .order_by("available_at", "pk")
        .values_list("pk", flat=True)[: max(1, min(50, limit))]
    )
    return sum(_deliver(pk, origin) for pk in ids if _claim(pk, now))


@shared_task(ignore_result=True)
def deliver_correction_ready_notices(*, asset_id):
    return drain_correction_ready_notices(asset_id=asset_id)
