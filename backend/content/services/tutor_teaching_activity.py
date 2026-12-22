"""Eight-week tutor activity from verified completed bookings, not recent list rows."""

from datetime import timedelta

from django.db.models import Count, DurationField, ExpressionWrapper, F, OuterRef, Subquery, Sum
from django.db.models.functions import TruncWeek
from django.utils import timezone

from content.models import LiveClassBooking, TutorAvailabilitySlot
from content.services.tutor_history import SAST, _hours


def tutor_teaching_activity(tutor, *, now=None):
    now = timezone.localtime(now or timezone.now(), SAST)
    monday = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=now.weekday())
    first = monday - timedelta(weeks=7)
    completed = (
        LiveClassBooking.objects.filter(
            slot__tutor=tutor,
            slot__starts_at__gte=first,
            slot__ends_at__lte=now,
            status=LiveClassBooking.Status.COMPLETED,
            gateway_verified_at__isnull=False,
        )
        .order_by()
    )
    # A teaching slot may have multiple booking rows. Count its duration only once.
    # If several topics exist for one slot, use the earliest recorded completed booking.
    topic = completed.filter(slot_id=OuterRef("pk")).order_by("created_at", "pk").values("topic")[:1]
    slots = (
        TutorAvailabilitySlot.objects.filter(tutor=tutor, pk__in=completed.values("slot_id"))
        .order_by()
    )
    duration = ExpressionWrapper(F("ends_at") - F("starts_at"), output_field=DurationField())
    total = slots.aggregate(sessions=Count("pk"), duration=Sum(duration))
    weeks = {}
    for offset in range(8):
        key = (first + timedelta(weeks=offset)).date().isoformat()
        weeks[key] = {"week": key, "sessions": 0, "hours": 0.0}
    for row in (
        slots.annotate(week=TruncWeek("starts_at", tzinfo=SAST))
        .values("week")
        .annotate(sessions=Count("pk"), duration=Sum(duration))
    ):
        weeks[row["week"].date().isoformat()].update(
            sessions=row["sessions"], hours=_hours(row["duration"]),
        )
    topics = [
        {"topic": row["topic"] or "Unspecified", "sessions": row["sessions"], "hours": _hours(row["duration"])}
        for row in (
            slots.annotate(topic=Subquery(topic))
            .values("topic")
            .annotate(sessions=Count("pk"), duration=Sum(duration))
            .order_by("-sessions", "topic")
        )
    ]
    student_rows = (
        completed.values("student_id", "student__first_name", "student__last_name", "programme", "level")
        .annotate(sessions=Count("slot_id", distinct=True))
        .order_by("-sessions", "student_id", "programme", "level")
    )
    students = [
        {
            "student": (
                f"{row['student__first_name']} {row['student__last_name']}".strip() or "Unnamed student"
            ),
            "course": f"{row['programme'].upper()} / {row['level']}",
            "sessions": row["sessions"],
        }
        for row in student_rows[:50]
    ]
    return {
        "start": first.date().isoformat(),
        "as_of": now.date().isoformat(),
        "sessions": total["sessions"],
        "active_students": completed.values("student_id").distinct().count(),
        "hours": _hours(total["duration"]),
        "weekly": list(weeks.values()),
        "topics": topics,
        "students": students,
        "student_rows": student_rows.count(),
    }
