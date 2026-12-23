"""Private, optional completion and resume emails. Never called by the Airflow worker."""

from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from .math_activity_review import mark_on_hold
from .math_lesson_watch import fingerprint
from .math_lesson_watch_models import MathLessonWatch as Watch
from .math_tutor_views import paid_access
from .services.official_letterhead import official_letterhead_email


def _site_origin():
    value = getattr(settings, "AMARIS_MATH_CLASSROOM_ORIGIN", "").rstrip("/")
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
            and not any((parsed.path, parsed.query, parsed.fragment))
            and not any(c.isspace() or c in "\\%" for c in value)
        ):
            return value
    except ValueError:
        pass
    return ""


def lesson_notice(kind, email, origin):
    validate_email(email)
    if kind == "congrats":
        subject = "Well done on finishing your Amaris correction lesson"
        line = (
            "Well done for finishing your correction lesson. Thank you for learning with Amaris! When you feel "
            "ready, try a fresh activity on the same topic."
        )
    elif kind == "reminder":
        subject = "Your Amaris correction lesson is ready to finish"
        line = "You started a correction lesson. Pick up where you left off whenever you’re ready."
    else:
        raise ValueError("Unknown lesson notice.")
    return official_letterhead_email(
        subject=subject, heading=subject, body_lines=[line, f"Sign in: {origin}/dashboard/ai-math-tutor"], to=[email]
    )


def _eligible(row):
    asset = row.asset
    student = asset.student
    activity = asset.generation.activity
    return (
        student.is_active
        and asset.generation.student_id == student.pk
        and activity.student_id == student.pk
        and activity.status == "final"
        and not mark_on_hold(activity)
        and bool(row.email_fingerprint)
        and row.email_fingerprint == fingerprint(student)
        and paid_access(student)
    )


def send_watch_notices(*, now=None, limit=20):
    if not getattr(settings, "AMARIS_MATH_CLASSROOM_WATCH_EMAILS_ENABLED", False):
        return 0
    if not getattr(settings, "AMARIS_MATH_CLASSROOM_WATCH_ENABLED", False):
        return 0
    origin = _site_origin()
    if not origin:
        return 0
    now = now or timezone.now()
    due = Q(finished_at__isnull=False, finished_at__gte=now - timedelta(days=2), congrats_claimed_at__isnull=True)
    due |= Q(
        finished_at__isnull=True,
        reminder_claimed_at__isnull=True,
        prefix_ms__gte=2000,
        last_advance_at__lte=now - timedelta(hours=48),
        last_advance_at__gte=now - timedelta(days=7),
    )
    eligible_rows = (
        Watch.objects.filter(
            due,
            asset__student__is_active=True,
            asset__status="ready",
            asset__kind="lesson",
            asset__generation__activity__isnull=False,
            asset__generation__activity__status="final",
        )
        .exclude(email_fingerprint="")
        .select_related("asset__student", "asset__generation__activity")
    )
    ids = list(
        eligible_rows.order_by(F("finished_at").desc(nulls_last=True), "pk").values_list("pk", flat=True)[
            : max(1, min(limit, 50))
        ]
    )
    sent = 0
    for pk in ids:
        with transaction.atomic():
            row = eligible_rows.select_for_update(of=("self",), skip_locked=True).filter(pk=pk).first()
            if row is None:
                continue
            kind = "congrats" if row.finished_at else "reminder"
            claimed, delivered = f"{kind}_claimed_at", f"{kind}_sent_at"
            if not _eligible(row):
                continue
            try:
                message = lesson_notice(kind, row.asset.student.email, origin)
            except ValidationError:
                continue
            # Commit a claim before contacting SMTP. If delivery is ambiguous,
            # do not automatically send a duplicate on a later worker run.
            setattr(row, claimed, now)
            row.save(update_fields=[claimed])
        try:
            # Recheck entitlement and late completion immediately before SMTP.
            with transaction.atomic():
                row = (
                    Watch.objects.select_related("asset__student", "asset__generation__activity")
                    .select_for_update(of=("self",))
                    .get(pk=pk)
                )
                if not _eligible(row) or (kind == "reminder" and row.finished_at):
                    continue
                if message.to != [row.asset.student.email]:
                    continue
                if message.send() == 1:
                    setattr(row, delivered, timezone.now())
                    row.save(update_fields=[delivered])
                    sent += 1
        except (OSError, ValueError):
            continue
    return sent
