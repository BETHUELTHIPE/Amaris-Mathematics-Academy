"""Five durable generation slots per verified student, based on SAST."""

from __future__ import annotations

import hashlib
import hmac
import math
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, Throttled

from .math_tutor_assets import MathTutorGeneration
from .models import StudentRecord

DAILY_LIMIT = 5
SAST = ZoneInfo("Africa/Johannesburg")


def _clock():
    now = timezone.now()
    day = now.astimezone(SAST).date()
    reset = datetime.combine(day + timedelta(days=1), time.min, tzinfo=SAST)
    return now, day, reset


def _digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _used_slots(student, day):
    return list(MathTutorGeneration.objects.filter(student=student, day=day).values_list("slot", flat=True))


def _status(used, reset):
    return {
        "videos_limit": DAILY_LIMIT,
        "videos_remaining": DAILY_LIMIT - len(used),
        "videos_reset_at": reset.isoformat(),
    }


def quota_status(student):
    _, day, reset = _clock()
    return _status(_used_slots(student, day), reset)


@transaction.atomic
def start_generation(student, attempt, token, *, activity_id=None):
    # All allocators lock the same student record. Uniqueness and the slot check
    # are also enforced by PostgreSQL; a cache outage cannot reset this count.
    StudentRecord.objects.select_for_update().only("pk").get(pk=student.pk)
    now, day, reset = _clock()
    fingerprint = _digest(token)
    used = _used_slots(student, day)
    existing = MathTutorGeneration.objects.filter(student=student, attempt=attempt).first()
    if existing is not None:
        if (
            existing.day != day
            or existing.expires_at <= now
            or not hmac.compare_digest(existing.solution_hash, fingerprint)
        ):
            raise PermissionDenied("This lesson attempt has expired or belongs to a different solution.")
        return existing, _status(used, reset), False
    if len(used) >= DAILY_LIMIT:
        raise Throttled(
            wait=max(1, math.ceil((reset - now).total_seconds())),
            detail="You’ve used all five video lessons for today. Your limit resets at midnight South African time.",
        )
    slot = next(slot for slot in range(1, DAILY_LIMIT + 1) if slot not in used)
    record = MathTutorGeneration.objects.create(
        student=student,
        day=day,
        slot=slot,
        attempt=attempt,
        solution_hash=fingerprint,
        activity_id=activity_id,
        expires_at=min(reset, now + timedelta(minutes=30)),
    )
    return record, _status([*used, slot], reset), True


def require_generation(student, generation, token, *, lock=False):
    now, day, _ = _clock()
    rows = MathTutorGeneration.objects.all()
    if lock:
        rows = rows.select_for_update()
    row = rows.filter(pk=generation, student=student, day=day, expires_at__gt=now).first()
    if row is None or not hmac.compare_digest(row.solution_hash, _digest(token)):
        raise PermissionDenied("A valid generation attempt for this lesson is required.")
    return row
