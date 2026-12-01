"""Read-only analytics for one tutor, derived from their live-class bookings.

What the data can and cannot say
--------------------------------
* A booking only becomes ``completed`` when an administrator marks it so, and Zoom attendance is
  not recorded. So "attendance" here means *session delivery*: paid sessions that have ended or
  been completed, versus paid sessions that were later cancelled. It is not per-student presence.
* Hours are the scheduled length of delivered sessions.
* "Student progress" is the history of sessions, subjects and topics per student, not marks.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date, datetime, timedelta

from django.utils import timezone

from content.models import LiveClassBooking

MIN_WEEKS = 4
MAX_WEEKS = 52
DEFAULT_WEEKS = 12
ROW_CAP = 5000
STUDENT_CAP = 200
ACTIVE_STUDENT_DAYS = 90
STUDENT_MONTHS = 6

NOTE = (
    "Attendance means session delivery: paid sessions that took place versus paid sessions that were "
    "cancelled. Individual student presence is not recorded yet. Sessions are counted as delivered once "
    "they have ended; an administrator marks them completed."
)


def clamp_weeks(value: int) -> int:
    return max(MIN_WEEKS, min(MAX_WEEKS, value))


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _hours(booking: LiveClassBooking) -> float:
    return max((booking.slot.ends_at - booking.slot.starts_at).total_seconds(), 0) / 3600


def _round(value: float) -> float:
    return round(value + 0.0, 2)


def _percent(part: int, whole: int) -> float | None:
    return round(part * 100 / whole, 1) if whole else None


def _classify(booking: LiveClassBooking, now: datetime) -> str | None:
    """completed | awaiting | upcoming | cancelled | None (not relevant to the tutor)."""
    status = booking.status
    if status == LiveClassBooking.Status.COMPLETED:
        return "completed"
    if status == LiveClassBooking.Status.CONFIRMED:
        return "awaiting" if booking.slot.ends_at <= now else "upcoming"
    # Only a cancellation *after* payment affects the tutor; unpaid holds that lapse do not.
    if status == LiveClassBooking.Status.CANCELLED and booking.paid_at is not None:
        return "cancelled"
    return None


def _student_name(booking: LiveClassBooking) -> str:
    student = booking.student
    return f"{student.first_name} {student.last_name}".strip() or "Student"


def _student_ref(tutor_id: int, student_id) -> str:
    return hashlib.sha256(f"{tutor_id}:{student_id}".encode()).hexdigest()[:12]


def build_tutor_analytics(tutor, *, weeks: int = DEFAULT_WEEKS, now: datetime | None = None) -> dict:
    weeks = clamp_weeks(weeks)
    now = now or timezone.now()
    local_today = timezone.localtime(now).date()
    this_week = _week_start(local_today)
    first_week = this_week - timedelta(weeks=weeks - 1)
    active_cutoff = now - timedelta(days=ACTIVE_STUDENT_DAYS)

    bookings = list(
        LiveClassBooking.objects.filter(
            slot__tutor=tutor,
            status__in=(
                LiveClassBooking.Status.CONFIRMED,
                LiveClassBooking.Status.COMPLETED,
                LiveClassBooking.Status.CANCELLED,
            ),
        )
        .select_related("slot", "student")
        .order_by("-slot__starts_at")[:ROW_CAP]
    )

    classified = [(booking, _classify(booking, now)) for booking in bookings]
    classified = [(booking, kind) for booking, kind in classified if kind is not None]
    # Only people with a paid (confirmed/completed) booking are ever listed as students.
    paid_student_ids = {booking.student_id for booking, kind in classified if kind != "cancelled"}

    weekly = {
        first_week + timedelta(weeks=index): {"completed": 0, "awaiting": 0, "cancelled": 0, "hours": 0.0}
        for index in range(weeks)
    }
    subject_hours: dict[str, float] = defaultdict(float)
    level_hours: dict[str, float] = defaultdict(float)
    totals = {"completed": 0, "awaiting": 0, "upcoming": 0, "cancelled": 0}
    hours_total = 0.0
    hours_period = 0.0
    students: dict = {}
    active_students: set = set()

    for booking, kind in classified:
        totals[kind] += 1
        delivered = kind in ("completed", "awaiting")
        hours = _hours(booking)
        starts_local = timezone.localtime(booking.slot.starts_at)
        week = _week_start(starts_local.date())

        if delivered:
            hours_total += hours
            subject_hours[booking.get_subject_display()] += hours
            level_hours[booking.level] += hours
        if week in weekly and kind != "upcoming":
            bucket = weekly[week]
            if delivered:
                bucket["completed" if kind == "completed" else "awaiting"] += 1
                bucket["hours"] += hours
                hours_period += hours
            else:
                bucket["cancelled"] += 1

        key = booking.student_id
        if key not in paid_student_ids:
            continue
        record = students.get(key)
        if record is None:
            record = students[key] = {
                "name": _student_name(booking),
                "completed": 0,
                "upcoming": 0,
                "cancelled": 0,
                "hours": 0.0,
                "subjects": set(),
                "levels": set(),
                "first": None,
                "last": None,
                "topics": [],
                "months": defaultdict(int),
            }
        if kind == "cancelled":
            record["cancelled"] += 1
            continue
        if kind == "upcoming":
            record["upcoming"] += 1
            active_students.add(key)
            continue
        record["completed"] += 1
        record["hours"] += hours
        record["subjects"].add(booking.get_subject_display())
        record["levels"].add(booking.level)
        day = starts_local.date()
        record["first"] = day if record["first"] is None else min(record["first"], day)
        record["last"] = day if record["last"] is None else max(record["last"], day)
        if booking.topic and booking.topic not in record["topics"] and len(record["topics"]) < 3:
            record["topics"].append(booking.topic)  # bookings are newest-first
        record["months"][(starts_local.year, starts_local.month)] += 1
        if booking.slot.starts_at >= active_cutoff:
            active_students.add(key)

    listed = students

    month_keys = []
    year, month = local_today.year, local_today.month
    for _ in range(STUDENT_MONTHS):
        month_keys.append((year, month))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    month_keys.reverse()

    student_rows = []
    for key, record in listed.items():
        student_rows.append(
            {
                "ref": _student_ref(tutor.pk, key),
                "name": record["name"],
                "sessions_delivered": record["completed"],
                "sessions_upcoming": record["upcoming"],
                "sessions_cancelled": record["cancelled"],
                "hours": _round(record["hours"]),
                "subjects": sorted(record["subjects"]),
                "first_session": record["first"].isoformat() if record["first"] else None,
                "last_session": record["last"].isoformat() if record["last"] else None,
                "recent_topics": record["topics"],
                "monthly_sessions": [
                    {"month": f"{y}-{m:02d}", "sessions": record["months"].get((y, m), 0)} for y, m in month_keys
                ],
            }
        )
    student_rows.sort(key=lambda row: (row["last_session"] or "", row["name"]), reverse=True)

    delivered_total = totals["completed"] + totals["awaiting"]
    return {
        "generated_at": now,
        "weeks": weeks,
        "timezone": str(timezone.get_current_timezone()),
        "note": NOTE,
        "overview": {
            "hours_delivered_total": _round(hours_total),
            "hours_delivered_period": _round(hours_period),
            "sessions_delivered": delivered_total,
            "sessions_completed": totals["completed"],
            "sessions_awaiting_completion": totals["awaiting"],
            "sessions_upcoming": totals["upcoming"],
            "sessions_cancelled": totals["cancelled"],
            "delivery_rate": _percent(delivered_total, delivered_total + totals["cancelled"]),
            "students_total": len(listed),
            "students_active": len(active_students & set(listed)),
            "average_session_hours": _round(hours_total / delivered_total) if delivered_total else 0.0,
        },
        "weekly": [
            {
                "week_start": week.isoformat(),
                "completed": values["completed"],
                "awaiting": values["awaiting"],
                "cancelled": values["cancelled"],
                "hours": _round(values["hours"]),
            }
            for week, values in sorted(weekly.items())
        ],
        "hours_by_subject": [
            {"label": label, "hours": _round(value)}
            for label, value in sorted(subject_hours.items(), key=lambda i: -i[1])
        ],
        "hours_by_level": [
            {"label": label, "hours": _round(value)}
            for label, value in sorted(level_hours.items(), key=lambda i: -i[1])
        ],
        "students": student_rows[:STUDENT_CAP],
    }
