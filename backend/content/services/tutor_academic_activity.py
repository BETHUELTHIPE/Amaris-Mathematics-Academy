"""Eight calendar weeks of tutor-recorded academic observations."""

from datetime import timedelta

from django.db.models import Avg, Count, OuterRef, Q, Subquery
from django.db.models.functions import ExtractIsoWeekDay, TruncWeek
from django.utils import timezone

from content.models import LiveClassBooking
from content.services.tutor_history import SAST
from content.tutor_academic_models import TutorAcademicRecord


def eligible_bookings(tutor, now):
    return LiveClassBooking.objects.filter(
        slot__tutor=tutor,
        slot__ends_at__lte=now,
        gateway_verified_at__isnull=False,
        status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED),
    )


def _percent(n, d):
    return round(100 * n / d, 1) if d else None


def _score(value):
    return round(float(value), 1) if value is not None else None


def tutor_academic_activity(tutor, now):
    local = timezone.localtime(now, SAST)
    first = local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=local.weekday() + 49)
    eligible = eligible_bookings(tutor, now).filter(slot__starts_at__gte=first).order_by()
    records = TutorAcademicRecord.objects.filter(booking__in=eligible).order_by()
    metrics = {
        "average": Avg("score"),
        "assessed": Count("pk", filter=Q(score__isnull=False)),
        "attended": Count("pk", filter=Q(attendance="attended")),
        "missed": Count("pk", filter=Q(attendance="missed")),
        "excused": Count("pk", filter=Q(attendance="excused")),
        "assigned": Count("pk", filter=Q(homework__in=("assigned", "submitted"))),
        "submitted": Count("pk", filter=Q(homework="submitted")),
    }

    def values(row):
        return {
            "average_score": _score(row["average"]),
            "assessed": row["assessed"],
            "attended": row["attended"],
            "missed": row["missed"],
            "excused": row["excused"],
            "attendance_rate": _percent(row["attended"], row["attended"] + row["missed"]),
            "homework_assigned": row["assigned"],
            "homework_submitted": row["submitted"],
            "homework_completion": _percent(row["submitted"], row["assigned"]),
        }

    totals = values(records.aggregate(**metrics))
    totals["eligible_bookings"] = eligible.count()
    weeks = {
        (first + timedelta(weeks=i))
        .date()
        .isoformat(): values(
            {"average": None, "assessed": 0, "attended": 0, "missed": 0, "excused": 0, "assigned": 0, "submitted": 0}
        )
        for i in range(8)
    }
    for row in (
        records.annotate(week=TruncWeek("booking__slot__starts_at", tzinfo=SAST)).values("week").annotate(**metrics)
    ):
        weeks[row["week"].date().isoformat()] = values(row)
    observed = [row["average_score"] for row in weeks.values() if row["average_score"] is not None]
    totals["score_change"] = round(observed[-1] - observed[0], 1) if len(observed) >= 2 else None
    scored = records.filter(score__isnull=False)
    topics = [
        {"topic": row["booking__topic"], "average_score": _score(row["average"]), "assessed": row["assessed"]}
        for row in scored.values("booking__topic")
        .annotate(average=Avg("score"), assessed=Count("pk"))
        .order_by("booking__topic")
    ]
    missed = dict.fromkeys(range(1, 8), 0)
    for row in (
        records.filter(attendance="missed")
        .annotate(day=ExtractIsoWeekDay("booking__slot__starts_at", tzinfo=SAST))
        .values("day")
        .annotate(count=Count("pk"))
    ):
        missed[row["day"]] = row["count"]
    top = list(
        scored.values("booking__student_id", "booking__student__first_name", "booking__student__last_name")
        .annotate(assessed=Count("pk"))
        .order_by("-assessed", "booking__student_id")[:3]
    )
    progress = []
    for person in top:
        series = dict.fromkeys(weeks, None)
        for row in (
            scored.filter(booking__student_id=person["booking__student_id"])
            .annotate(week=TruncWeek("booking__slot__starts_at", tzinfo=SAST))
            .values("week")
            .annotate(average=Avg("score"))
        ):
            series[row["week"].date().isoformat()] = _score(row["average"])
        progress.append(
            {
                "student": f"{person['booking__student__first_name']} {person['booking__student__last_name']}".strip()
                or "Unnamed student",
                "weekly": [{"week": key, "average_score": value} for key, value in series.items()],
            }
        )
    # Per student/course averages and first-to-last assessment change. No identities from other tutors.
    source = scored.filter(
        booking__student_id=OuterRef("student_id"),
        booking__programme=OuterRef("programme"),
        booking__level=OuterRef("level"),
        booking__subject=OuterRef("subject"),
    )
    students = (
        eligible.values("student_id", "student__first_name", "student__last_name", "programme", "level", "subject")
        .annotate(
            sessions=Count("slot_id", distinct=True, filter=Q(status=LiveClassBooking.Status.COMPLETED)),
            average=Avg("academic_record__score"),
            assessed=Count("pk", filter=Q(academic_record__score__isnull=False)),
            first_score=Subquery(source.order_by("booking__slot__starts_at", "pk").values("score")[:1]),
            last_score=Subquery(source.order_by("-booking__slot__starts_at", "-pk").values("score")[:1]),
        )
        .order_by("-sessions", "student_id", "programme", "level", "subject")
    )
    student_rows = [
        {
            "student": f"{row['student__first_name']} {row['student__last_name']}".strip() or "Unnamed student",
            "course": f"{row['programme'].upper()} / {row['level']} / {row['subject'].replace('_', ' ')}",
            "sessions": row["sessions"],
            "average_score": _score(row["average"]),
            "change": row["last_score"] - row["first_score"] if row["assessed"] >= 2 else None,
        }
        for row in students[:50]
    ]
    return {
        "totals": totals,
        "weekly": [{"week": key, **value} for key, value in weeks.items()],
        "topics": topics,
        "missed_weekdays": [{"day": day, "missed": count} for day, count in missed.items()],
        "individual_progress": progress,
        "students": student_rows,
        "student_rows": students.count(),
    }
