"""Students ask any tutor for any time; the tutor accepts or declines with a reason.

The time is held while the tutor decides, and again while the student pays, so a tutor
can never be booked by two students for overlapping hours.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from content.models import (
    LIVE_CLASS_MAX_HOURS,
    BookingAdminEmail,
    LiveClassBooking,
    StudentRecord,
    TutorAvailabilitySlot,
    holding_booking_q,
)

from .booking_admin_emails import record_booking_event
from .live_class_recordings import AGREEMENT_NEEDED
from .live_classes import LIVE_CLASS_PRICE
from .student_alerts import alert_booking_sent
from .zoom_links import can_change_zoom_link

TUTOR_GROUP = "Tutors"
MIN_NOTICE = timedelta(hours=1)
MAX_AHEAD = timedelta(days=365)
ANSWER_WINDOW = timedelta(hours=24)
PAYMENT_WINDOW = timedelta(hours=24)
# The tutor must answer early enough to leave the student time to pay.
ANSWER_BEFORE_START = timedelta(minutes=15)
# Requests are unlimited over time; this only stops one account holding every tutor at once.
MAX_WAITING_REQUESTS = 10

SUGGESTION_STEP = timedelta(minutes=30)
SUGGESTION_DAYS = 7
MAX_SUGGESTIONS = 4


class RequestError(Exception):
    """A message the student or tutor can act on."""


@dataclass(eq=False)
class TutorBusy(Exception):
    detail: str
    suggested_times: list[datetime] = field(default_factory=list)
    free_tutors: list = field(default_factory=list)


def bookable_tutors():
    return get_user_model().objects.filter(is_active=True, groups__name=TUTOR_GROUP).distinct()


def tutor_name(tutor) -> str:
    return tutor.get_full_name().strip() or tutor.get_username()


def request_unanswered(booking: LiveClassBooking) -> bool:
    return (
        booking.slot.requested
        and booking.status == LiveClassBooking.Status.EXPIRED
        and booking.tutor_answered_at is None
    )


def _holding(tutor_ids, starts_at, ends_at, now):
    return LiveClassBooking.objects.filter(
        holding_booking_q(now),
        slot__tutor_id__in=tutor_ids,
        slot__starts_at__lt=ends_at,
        slot__ends_at__gt=starts_at,
    )


def _is_day(moment: datetime) -> bool:
    return 6 <= timezone.localtime(moment).hour < 18


def suggest_times(tutor_ids, starts_at: datetime, hours: int, *, now: datetime) -> list[datetime]:
    """Free starts near the wanted one: next, previous, the other half of the day, next day."""
    if not tutor_ids:
        return []
    length = timedelta(hours=hours)
    earliest = now + MIN_NOTICE
    window_start = starts_at - timedelta(hours=12)
    window_end = starts_at + timedelta(days=SUGGESTION_DAYS)
    busy = defaultdict(list)
    for tutor_id, begin, end in _holding(tutor_ids, window_start, window_end + length, now).values_list(
        "slot__tutor_id", "slot__starts_at", "slot__ends_at"
    ):
        busy[tutor_id].append((begin, end))

    def free(moment):
        return moment >= earliest and any(
            all(moment >= end or moment + length <= begin for begin, end in busy[tutor_id]) for tutor_id in tutor_ids
        )

    steps = (window_end - starts_at) // SUGGESTION_STEP
    later = [starts_at + SUGGESTION_STEP * i for i in range(1, steps + 1)]
    earlier = [starts_at - SUGGESTION_STEP * i for i in range(1, 25)]
    choices = (
        next(filter(free, later), None),
        next(filter(free, earlier), None),
        next((moment for moment in later if _is_day(moment) != _is_day(starts_at) and free(moment)), None),
        next(filter(free, (starts_at + timedelta(days=i) for i in range(1, SUGGESTION_DAYS + 1))), None),
    )
    return sorted({moment for moment in choices if moment is not None})[:MAX_SUGGESTIONS]


def free_tutors(starts_at: datetime, hours: int, *, now: datetime, exclude=()):
    tutors = bookable_tutors().exclude(pk__in=exclude)
    ends_at = starts_at + timedelta(hours=hours)
    busy = _holding(tutors.values("pk"), starts_at, ends_at, now).values("slot__tutor_id")
    return tutors.exclude(pk__in=busy)


def _reserve(tutor_id, *, student, details, agreed_at, starts_at, hours, topic, key, now) -> LiveClassBooking | None:
    """Create the request, or return None when the tutor is already booked for any part of it."""
    ends_at = starts_at + timedelta(hours=hours)
    with transaction.atomic():
        # The same lock is taken by every checkout and slot edit for this tutor.
        get_user_model().objects.select_for_update().get(pk=tutor_id)
        if _holding([tutor_id], starts_at, ends_at, now).exists():
            return None
        slot = TutorAvailabilitySlot.objects.create(
            tutor_id=tutor_id, starts_at=starts_at, ends_at=ends_at, is_active=False, requested=True, **details
        )
        booking = LiveClassBooking.objects.create(
            reference=f"LCB-{key}",
            idempotency_key=key,
            student=student,
            slot=slot,
            topic=topic,
            amount=LIVE_CLASS_PRICE * hours,
            status=LiveClassBooking.Status.REQUESTED,
            hold_expires_at=min(now + ANSWER_WINDOW, starts_at - ANSWER_BEFORE_START),
            recording_agreed_at=agreed_at,
            **details,
        )
        record_booking_event(booking, BookingAdminEmail.Event.BOOKED)
        alert_booking_sent(booking)
        return booking


def _existing_request(key, *, student, tutor_id, starts_at, hours, topic) -> LiveClassBooking | None:
    booking = LiveClassBooking.objects.select_related("slot", "slot__tutor").filter(idempotency_key=key).first()
    if booking is None:
        return None
    if (
        booking.student_id != student.pk
        or not booking.slot.requested
        or booking.slot.starts_at != starts_at
        or booking.slot.duration_hours != hours
        or booking.topic != topic
        or (tutor_id and booking.slot.tutor_id != tutor_id)
    ):
        raise RequestError("This booking was already sent with different details. Reload the page and try again.")
    return booking


def request_live_class(
    *,
    student: StudentRecord,
    programme: str,
    subject: str,
    level: str,
    topic: str,
    starts_at: datetime,
    hours: int,
    idempotency_key: str,
    tutor_id: int | None = None,
    recording_agreed: bool = False,
) -> LiveClassBooking:
    now = timezone.now()
    topic = " ".join(topic.split())
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", idempotency_key):
        raise RequestError("Invalid booking key.")
    if not student.is_active:
        raise RequestError("Inactive students cannot book live classes.")
    if not 1 <= hours <= LIVE_CLASS_MAX_HOURS:
        raise RequestError(f"Choose 1 to {LIVE_CLASS_MAX_HOURS} whole hours.")
    wanted = {"student": student, "starts_at": starts_at, "hours": hours, "topic": topic}
    if existing := _existing_request(idempotency_key, tutor_id=tutor_id, **wanted):
        return existing
    if settings.LIVE_CLASS_RECORDING_ENABLED and not recording_agreed:
        raise RequestError(AGREEMENT_NEEDED)
    if starts_at < now + MIN_NOTICE:
        raise RequestError("Choose a time at least 1 hour from now, so the tutor can answer.")
    if timezone.localdate(starts_at) > timezone.localdate(now + MAX_AHEAD):  # All of the last day is offered.
        raise RequestError("Choose a time within the next 12 months.")
    waiting = LiveClassBooking.objects.filter(
        student=student, status=LiveClassBooking.Status.REQUESTED, hold_expires_at__gt=now
    ).count()
    if waiting >= MAX_WAITING_REQUESTS:
        raise RequestError(
            f"You have {MAX_WAITING_REQUESTS} bookings waiting for a tutor's answer. "
            "Wait for an answer before you send another."
        )

    if tutor_id:
        tutor = bookable_tutors().filter(pk=tutor_id).first()
        if tutor is None:
            raise RequestError("This tutor is no longer available. Choose another tutor.")
        candidates = [tutor.pk]
    else:
        # Share the work: the free tutor with the fewest upcoming classes is asked first.
        upcoming = holding_booking_q(now, "live_class_slots__bookings__") & Q(live_class_slots__ends_at__gt=now)
        candidates = list(
            get_user_model()
            .objects.filter(pk__in=free_tutors(starts_at, hours, now=now).values("pk"))
            .annotate(upcoming=Count("live_class_slots__bookings", filter=upcoming, distinct=True))
            .order_by("upcoming", "pk")
            .values_list("pk", flat=True)
        )

    details = {"programme": programme, "subject": subject, "level": level}
    agreed_at = now if settings.LIVE_CLASS_RECORDING_ENABLED else None
    for candidate in candidates:
        try:
            booking = _reserve(candidate, details=details, agreed_at=agreed_at, key=idempotency_key, now=now, **wanted)
        except IntegrityError:
            # The same form was submitted twice at the same moment.
            if existing := _existing_request(idempotency_key, tutor_id=tutor_id, **wanted):
                return existing
            raise
        if booking is not None:
            return booking

    if tutor_id:
        raise TutorBusy(
            f"{tutor_name(tutor)} is already booked for this time. Try one of these times, day or night.",
            suggest_times([tutor.pk], starts_at, hours, now=now),
            list(free_tutors(starts_at, hours, now=now, exclude=[tutor.pk]).order_by("first_name", "last_name")[:4]),
        )
    everyone = list(bookable_tutors().values_list("pk", flat=True))
    if not everyone:
        raise RequestError("No tutors have been added yet. Please contact the academy.")
    raise TutorBusy(
        "All our tutors are booked for this time. Try one of these times, day or night.",
        suggest_times(everyone, starts_at, hours, now=now),
    )


def answer_request(*, tutor, reference: str, accept: bool, zoom_join_url: str = "", reason: str = ""):
    """Record the tutor's one answer. Returns None when the request is not this tutor's."""
    now = timezone.now()
    with transaction.atomic():
        found = LiveClassBooking.objects.filter(reference=reference, slot__tutor=tutor, slot__requested=True).first()
        if found is None:
            return None
        # Same order as checkout: the slot first, then its booking.
        slot = TutorAvailabilitySlot.objects.select_for_update().get(pk=found.slot_id)
        booking = LiveClassBooking.objects.select_for_update().get(pk=found.pk)
        if booking.status != LiveClassBooking.Status.REQUESTED:
            raise RequestError("This booking has already been answered or has ended.")
        if booking.hold_expires_at <= now:
            raise RequestError("The time to answer this booking has passed. The student can book you again.")
        booking.tutor_answered_at = now
        if accept:
            if not zoom_join_url:
                raise RequestError("Add your Zoom meeting link to accept.")
            slot.zoom_join_url = zoom_join_url
            slot.is_active = True
            slot.save(update_fields=("zoom_join_url", "is_active", "updated_at"))
            booking.status = LiveClassBooking.Status.PENDING_PAYMENT
            booking.hold_expires_at = min(now + PAYMENT_WINDOW, slot.starts_at)
        else:
            reason = " ".join(reason.split())
            if len(reason) < 5:
                raise RequestError("Tell the student why you are declining.")
            booking.status = LiveClassBooking.Status.DECLINED
            booking.decline_reason = reason[:500]
        booking.save(update_fields=("status", "tutor_answered_at", "decline_reason", "hold_expires_at", "updated_at"))
        record_booking_event(booking, BookingAdminEmail.Event.ACCEPTED if accept else BookingAdminEmail.Event.DECLINED)
        return booking


def change_zoom_link(*, tutor, reference: str, zoom_join_url: str):
    """Give an accepted or paid class a new Zoom link. Returns None when the class is not this tutor's."""
    with transaction.atomic():
        found = LiveClassBooking.objects.filter(reference=reference, slot__tutor=tutor).first()
        if found is None:
            return None
        slot = TutorAvailabilitySlot.objects.select_for_update().get(pk=found.slot_id)
        booking = LiveClassBooking.objects.select_for_update().get(pk=found.pk)
        booking.slot = slot
        if not can_change_zoom_link(booking):
            raise RequestError("The Zoom link can be changed only for an accepted or paid class that has not ended.")
        slot.zoom_join_url = zoom_join_url
        slot.save(update_fields=("zoom_join_url", "updated_at"))
        return booking
