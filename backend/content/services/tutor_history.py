"""Database aggregates for tutor history, independent of recent dashboard rows."""

from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Count, DurationField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from content.models import LiveClassBooking, TutorAvailabilitySlot
from content.tutor_finance_models import TutorEarning

SAST = ZoneInfo("Africa/Johannesburg")
ZERO = Decimal("0.00")


def _hours(value):
    return float((value or timedelta()) / timedelta(hours=1))


def _money(value):
    return f"{value or ZERO:.2f}"


def _month_offset(value, offset):
    year, month = divmod(value.year * 12 + value.month - 1 + offset, 12)
    return value.replace(year=year, month=month + 1, day=1)


def tutor_history(tutor, *, now=None):
    """All-time totals and the latest 12 calendar months, including empty months.

    Booking/slot activity uses scheduled start time; earnings use payment verification
    time, excluding reversed ledger entries. Hours are scheduled hours of distinct
    completed, gateway-verified slots, not measured Zoom attendance.
    """
    now = timezone.localtime(now or timezone.now(), SAST)
    current = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    first = _month_offset(current, -11)
    end = _month_offset(current, 1)
    slots = TutorAvailabilitySlot.objects.filter(tutor=tutor).order_by()
    bookings = LiveClassBooking.objects.filter(slot__tutor=tutor).order_by()
    published = slots.filter(requested=False)
    completed = bookings.filter(
        status=LiveClassBooking.Status.COMPLETED,
        gateway_verified_at__isnull=False,
    )
    taught_slots = slots.filter(pk__in=completed.values("slot_id"))
    earnings = (
        TutorEarning.objects.filter(tutor=tutor, currency="ZAR").exclude(state=TutorEarning.State.REVERSED).order_by()
    )
    duration = ExpressionWrapper(F("ends_at") - F("starts_at"), output_field=DurationField())
    totals = bookings.aggregate(
        bookings=Count("pk"),
        completed_bookings=Count(
            "pk",
            filter=Q(status=LiveClassBooking.Status.COMPLETED, gateway_verified_at__isnull=False),
        ),
        students=Count(
            "student_id",
            distinct=True,
            filter=Q(status=LiveClassBooking.Status.COMPLETED, gateway_verified_at__isnull=False),
        ),
    )
    teaching = taught_slots.aggregate(sessions=Count("pk"), duration=Sum(duration))
    totals.update(
        slots=published.count(),
        completed_sessions=teaching["sessions"],
        scheduled_teaching_hours=_hours(teaching["duration"]),
        earnings=_money(earnings.aggregate(total=Sum("tutor_amount"))["total"]),
    )

    months = {}
    for offset in range(12):
        key = _month_offset(first, offset).strftime("%Y-%m")
        months[key] = {
            "month": key,
            "slots": 0,
            "bookings": 0,
            "completed_bookings": 0,
            "completed_sessions": 0,
            "scheduled_teaching_hours": 0.0,
            "earnings": "0.00",
        }

    for row in (
        published.filter(starts_at__gte=first, starts_at__lt=end)
        .annotate(month=TruncMonth("starts_at", tzinfo=SAST))
        .values("month")
        .annotate(count=Count("pk"))
    ):
        months[row["month"].strftime("%Y-%m")]["slots"] = row["count"]
    for row in (
        bookings.filter(slot__starts_at__gte=first, slot__starts_at__lt=end)
        .annotate(month=TruncMonth("slot__starts_at", tzinfo=SAST))
        .values("month")
        .annotate(
            count=Count("pk"),
            completed=Count(
                "pk",
                filter=Q(status=LiveClassBooking.Status.COMPLETED, gateway_verified_at__isnull=False),
            ),
        )
    ):
        month = months[row["month"].strftime("%Y-%m")]
        month.update(bookings=row["count"], completed_bookings=row["completed"])
    for row in (
        taught_slots.filter(starts_at__gte=first, starts_at__lt=end)
        .annotate(month=TruncMonth("starts_at", tzinfo=SAST))
        .values("month")
        .annotate(sessions=Count("pk"), duration=Sum(duration))
    ):
        month = months[row["month"].strftime("%Y-%m")]
        month.update(completed_sessions=row["sessions"], scheduled_teaching_hours=_hours(row["duration"]))
    for row in (
        earnings.filter(payment_verified_at__gte=first, payment_verified_at__lt=end)
        .annotate(month=TruncMonth("payment_verified_at", tzinfo=SAST))
        .values("month")
        .annotate(total=Sum("tutor_amount"))
    ):
        months[row["month"].strftime("%Y-%m")]["earnings"] = _money(row["total"])
    return {"currency": "ZAR", "timezone": str(SAST), "totals": totals, "monthly": list(months.values())}
