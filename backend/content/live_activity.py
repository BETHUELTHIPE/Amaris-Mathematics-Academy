"""What students, tutors and staff are doing now, counted from the academy's own records.

Every figure comes from a saved date or status. Nothing is estimated. Students who only read pages count as
active, but the charts count only what someone did, such as booking, paying or handing in work.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.contrib.admin.models import LogEntry
from django.core.cache import cache
from django.db.models import Count, F
from django.db.models.functions import TruncDay, TruncHour, TruncMinute
from django.urls import reverse
from django.utils import timezone

from ops.shared_airflow.workflow_catalog import CATALOG

from .library_models import LibraryResource
from .models import (
    Enrollment,
    LiveClassBooking,
    LiveClassRecording,
    Payment,
    StudentRecord,
    TutorAvailabilitySlot,
    VideoAsset,
    VideoRequest,
)
from .student_page_models import StudentPageView
from .tutor_academic_models import TutorAcademicRecord
from .tutor_personnel_models import TutorPersonnelRecord
from .tutor_workflow_admin import _roster, _status_data, _tutors
from .zoom_attendance_views import tutor_presence_enabled

REFRESH_SECONDS = 10
CACHE_SECONDS = 8
STAGES_CACHE_SECONDS = 45
ACTIVE_MINUTES = 15
FEED_ROWS = 25


@dataclass(frozen=True)
class Source:
    """One kind of recorded event: the model, the date it happened, and who did it."""

    label: str
    model: Any
    at: str
    person: str
    mix: str
    filters: dict = field(default_factory=dict)

    def rows(self, start, end):
        return self.model._default_manager.filter(
            **{f"{self.at}__gte": start, f"{self.at}__lte": end}, **self.filters
        ).order_by()


STUDENT_SOURCES = (
    Source("Created an account", StudentRecord, "created_at", "", "Accounts"),
    Source("Booked a live class", LiveClassBooking, "created_at", "student", "Live classes"),
    Source("Paid for a live class", LiveClassBooking, "gateway_verified_at", "student", "Payments"),
    Source("Joined a class on Zoom", TutorAcademicRecord, "zoom_joined_at", "booking__student", "Live classes"),
    Source(
        "Handed in homework", TutorAcademicRecord, "homework_submitted_at", "booking__student", "Lessons and homework"
    ),
    Source("Started a course order", Payment, "created_at", "student", "Courses"),
    Source("Paid for a course", Payment, "gateway_verified_at", "student", "Payments"),
    Source("Joined a course", Enrollment, "enrolled_at", "student", "Courses"),
    Source("Made progress in a lesson", Enrollment, "progress_updated_at", "student", "Lessons and homework"),
    Source("Asked for a video", VideoRequest, "created_at", "student", "Video requests"),
    Source("Paid for a video", VideoRequest, "gateway_verified_at", "student", "Payments"),
)
TUTOR_SOURCES = (
    Source("Opened a class time", TutorAvailabilitySlot, "created_at", "tutor", "Class times", {"requested": False}),
    Source("Answered a class request", LiveClassBooking, "tutor_answered_at", "slot__tutor", "Class requests"),
    Source("Saved a class recording", LiveClassRecording, "saved_at", "booking__slot__tutor", "Videos"),
    Source(
        "Uploaded a lesson video",
        VideoAsset,
        "created_at",
        "submitted_by",
        "Videos",
        {"submitted_by__groups__name": "Tutors"},
    ),
    Source(
        "Finished a requested video",
        VideoRequest,
        "video_ready_at",
        "assigned_tutor",
        "Videos",
        {"assigned_tutor__isnull": False},
    ),
    Source(
        "Added a Library file",
        LibraryResource,
        "created_at",
        "uploaded_by",
        "Library files",
        {"uploaded_by__groups__name": "Tutors"},
    ),
    Source("Sent a staff form", TutorPersonnelRecord, "submitted_at", "tutor", "Staff forms"),
)
ADMIN_SOURCES = (Source("Changed a record in the admin", LogEntry, "action_time", "user", "Admin"),)
AUDIENCES = (
    ("student", "Students", STUDENT_SOURCES),
    ("tutor", "Tutors", TUTOR_SOURCES),
    ("admin", "Admins", ADMIN_SOURCES),
)

# length, step of one point, how the database groups it, and the label of each point
RANGES: dict[str, tuple[str, timedelta, timedelta, Callable, str]] = {
    "hour": ("Last hour", timedelta(hours=1), timedelta(minutes=5), TruncMinute, "%H:%M"),
    "day": ("Last 24 hours", timedelta(hours=24), timedelta(hours=1), TruncHour, "%H:%M"),
    "week": ("Last 7 days", timedelta(days=7), timedelta(days=1), TruncDay, "%a %d %b"),
    "month": ("Last 30 days", timedelta(days=30), timedelta(days=1), TruncDay, "%d %b"),
}
DEFAULT_RANGE = "day"

BOOKING_GROUPS = (
    ("Confirmed or finished", ("confirmed", "completed")),
    ("Waiting for tutor", ("requested",)),
    ("Waiting for payment", ("pending_payment",)),
    ("Payment to check", ("payment_review",)),
    ("Declined, cancelled or expired", ("declined", "cancelled", "expired")),
)
VIDEO_GROUPS = (
    ("Ready to watch", ("ready",)),
    ("Being made", ("tutor_assigned", "recording", "processing", "review")),
    ("Waiting for a tutor", ("queued",)),
    ("Waiting for payment", ("pending_payment", "payment_review")),
    ("Cancelled", ("cancelled",)),
)
ANSWER_BINS = (
    (1, "<1 h"),
    (3, "1–3 h"),
    (6, "3–6 h"),
    (12, "6–12 h"),
    (24, "12–24 h"),
    (None, ">24 h"),
)

TUTOR_LABELS = {"present": "Teaching on Zoom", "scheduled": "In a booked class time", "idle": "No class now"}


def _floor(moment, step):
    local = timezone.localtime(moment)
    if step >= timedelta(days=1):
        return local.replace(hour=0, minute=0, second=0, microsecond=0)
    minutes = int(step.total_seconds() // 60)
    minute = local.minute - local.minute % minutes if minutes < 60 else 0
    return local.replace(minute=minute, second=0, microsecond=0)


def _timeline(name, now):
    _, length, step, group, label = RANGES[name]
    last = _floor(now, step)
    points = [last - step * n for n in range(round(length / step) - 1, -1, -1)]
    start = points[0]
    index = {point: n for n, point in enumerate(points)}
    series, mixes = [], {}
    for key, title, sources in AUDIENCES:
        values = [0] * len(points)
        mix: Counter[str] = Counter()
        for source in sources:
            grouped = (
                source.rows(start, now).annotate(live_at=group(source.at)).values("live_at").annotate(n=Count("pk"))
            )
            for row in grouped:
                position = index.get(_floor(row["live_at"], step))
                if position is not None:
                    values[position] += row["n"]
                    mix[source.mix] += row["n"]
        series.append({"key": key, "name": title, "values": values, "total": sum(values)})
        mixes[key] = mix
    return start, [point.strftime(label) for point in points], series, mixes


def _pie(title, detail, counts, limit=5):
    """At most five parts, largest first. The rest become one part, so colours never repeat."""
    parts = [(name, n) for name, n in counts if n]
    if len(parts) > limit:
        parts.sort(key=lambda part: -part[1])
        parts = [*parts[: limit - 1], ("Other", sum(n for _, n in parts[limit - 1 :]))]
    return {"title": title, "detail": detail, "parts": [{"name": name, "value": n} for name, n in parts]}


def _by_status(queryset):
    return {row["status"]: row["n"] for row in queryset.order_by().values("status").annotate(n=Count("pk"))}


def _grouped(counts, groups):
    return [(label, sum(counts.get(status, 0) for status in statuses)) for label, statuses in groups]


def _payments(start, now):
    """Course, class and video payments as one picture: paid, still open, or in need of a look."""
    period = {"created_at__gte": start, "created_at__lte": now}
    totals: Counter[str] = Counter()
    groups = {
        "Paid": (
            "paid",
            "confirmed",
            "completed",
            "queued",
            "tutor_assigned",
            "recording",
            "processing",
            "review",
            "ready",
        ),
        "Not paid yet": ("pending", "pending_payment"),
        "To check": ("payment_review",),
        "Failed, cancelled or refunded": ("failed", "cancelled", "refunded", "expired"),
    }
    names = {status: name for name, statuses in groups.items() for status in statuses}
    for model in (Payment, LiveClassBooking, VideoRequest):
        for status, n in _by_status(model.objects.filter(**period)).items():
            if status in names:  # A class still waiting for its tutor has nothing to pay yet.
                totals[names[status]] += n
    return [(name, totals[name]) for name in groups]


def _histograms(start, now):
    hours = [0] * 24
    for moment in LiveClassBooking.objects.filter(created_at__gte=start, created_at__lte=now).values_list(
        "slot__starts_at", flat=True
    ):
        hours[timezone.localtime(moment).hour] += 1
    progress = [0] * 10
    for percent in Enrollment.objects.filter(status__in=("active", "completed")).values_list(
        "progress_percent", flat=True
    ):
        progress[min(9, int(percent) // 10)] += 1
    answers = [0] * len(ANSWER_BINS)
    for asked, answered in LiveClassBooking.objects.filter(
        tutor_answered_at__gte=start, tutor_answered_at__lte=now
    ).values_list("created_at", "tutor_answered_at"):
        if answered is None:
            continue
        waited = (answered - asked).total_seconds() / 3600
        answers[next(n for n, (limit, _) in enumerate(ANSWER_BINS) if limit is None or waited < limit)] += 1
    return [
        {
            "title": "Class times students choose",
            "detail": "Classes booked in this period, by the hour they start.",
            "unit": "classes",
            "tone": "student",
            "bins": [{"name": f"{hour:02d}:00", "value": n} for hour, n in enumerate(hours)],
        },
        {
            "title": "How far students are in their courses",
            "detail": "Every active or completed course place today, by progress.",
            "unit": "course places",
            "tone": "student",
            "bins": [
                {"name": f"{n * 10}–{100 if n == 9 else n * 10 + 9}%", "value": v} for n, v in enumerate(progress)
            ],
        },
        {
            "title": "How fast tutors answer class requests",
            "detail": "Requests answered in this period, by time waited.",
            "unit": "requests",
            "tone": "tutor",
            "bins": [{"name": name, "value": n} for (_, name), n in zip(ANSWER_BINS, answers, strict=True)],
        },
    ]


def _active_students(now):
    since = now - timedelta(minutes=ACTIVE_MINUTES)
    people = set(
        StudentPageView.objects.filter(last_seen_at__gte=since, last_seen_at__lte=now).values_list("student", flat=True)
    )
    for source in STUDENT_SOURCES:
        people.update(source.rows(since, now).values_list(source.person or "pk", flat=True))
    return len(people)


def _now_tiles(now, tutors, presence):
    running = LiveClassBooking.objects.filter(status="confirmed", slot__starts_at__lte=now, slot__ends_at__gt=now)
    today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    bookings = reverse("admin:content_liveclassbooking_changelist")
    videos = reverse("admin:content_videorequest_changelist")
    teaching = tutors["present"] if presence else tutors["scheduled"]
    return [
        {
            "name": "Students active",
            "value": _active_students(now),
            "detail": f"Used the website in the last {ACTIVE_MINUTES} minutes",
            "url": reverse("admin:amaris_student_workflows"),
        },
        {
            "name": "Live classes now",
            "value": running.count(),
            "detail": "Confirmed and in progress",
            "url": f"{bookings}?status__exact=confirmed",
        },
        {
            "name": "Tutors teaching",
            "value": teaching,
            "detail": "Seen on Zoom" if presence else "By the class timetable",
            "url": reverse("admin:amaris_tutor_workflows"),
        },
        {
            "name": "Classes still to come today",
            "value": LiveClassBooking.objects.filter(
                status="confirmed", slot__starts_at__gt=now, slot__starts_at__lt=today + timedelta(days=1)
            ).count(),
            "detail": "Confirmed",
            "url": f"{bookings}?status__exact=confirmed",
        },
        {
            "name": "Waiting for a tutor",
            "value": LiveClassBooking.objects.filter(status="requested").count(),
            "detail": "Class requests not answered",
            "url": f"{bookings}?status__exact=requested",
        },
        {
            "name": "Videos being made",
            "value": VideoRequest.objects.filter(
                status__in=("queued", "tutor_assigned", "recording", "processing", "review")
            ).count(),
            "detail": "Paid and not ready yet",
            "url": videos,
        },
    ]


def _feed(now, start):
    """The newest recorded events of everyone, newest first."""
    found = []
    for key, _, sources in AUDIENCES:
        for source in sources:
            prefix = f"{source.person}__" if source.person else ""
            fields = {
                "live_at": F(source.at),
                "live_first": F(f"{prefix}first_name"),
                "live_last": F(f"{prefix}last_name"),
            }
            for row in source.rows(start, now).annotate(**fields).order_by(f"-{source.at}").values(*fields)[:FEED_ROWS]:
                name = " ".join(part for part in (row["live_first"], row["live_last"]) if part)
                found.append((row["live_at"], key, name or "Name not recorded", source.label))
    found.sort(key=lambda row: row[0], reverse=True)
    today = timezone.localdate(now)
    rows = []
    for when, key, name, label in found[:FEED_ROWS]:
        local = timezone.localtime(when)
        rows.append(
            {
                "at": local.strftime("%H:%M" if local.date() == today else "%d %b, %H:%M"),
                "who": key,
                "name": name,
                "did": label,
            }
        )
    return rows


def _stages(now):
    """For each workflow, how many of its newest records have passed each step."""
    saved = cache.get("admin:live-activity:stages")
    if saved is not None:
        return saved
    from .management.commands.export_workflow_snapshot import SAMPLE_LIMIT, collect

    data = collect(now)["workflows"]
    result = []
    for audience, streams in CATALOG.items():
        flows = []
        for stream, labels in streams.items():
            record = data[audience][stream]
            flows.append(
                {
                    "name": stream.replace("-", " ").capitalize(),
                    "records": record["sampled"],
                    "url": (
                        reverse("admin:amaris_student_workflow_detail", args=[stream])
                        if audience == "student"
                        else reverse("admin:amaris_tutor_workflows")
                    ),
                    "steps": [
                        {
                            "name": label,
                            "done": counts["done"],
                            "waiting": counts["waiting"],
                            "attention": counts["attention"],
                        }
                        for label, counts in zip(labels, record["stages"], strict=True)
                    ],
                }
            )
        result.append({"who": audience, "limit": SAMPLE_LIMIT, "flows": flows})
    cache.set("admin:live-activity:stages", result, STAGES_CACHE_SECONDS)
    return result


def _airflow():
    """A short line on Airflow's own checks. None while Airflow is not connected."""
    from amaris_cms.airflow_runs import report, snapshot

    source = snapshot()
    if source["state"] == "disabled":
        return None
    if source["state"] != "live":
        return {"state": "bad", "text": "Airflow's records cannot be read just now."}
    views = [report(source, audience) for audience in CATALOG]
    total = sum(view["total_registered"] for view in views)
    paused = sum(view["live"]["paused"] for view in views)
    passed = sum(view["totals"]["success"] for view in views)
    failed = sum(view["totals"]["failed"] for view in views)
    text = (
        f"{total - paused} of {total} workflow checks are switched on. "
        f"In 24 hours, {passed} passed and {failed} failed."
    )
    return {"state": "caution" if paused or failed else "good", "text": text}


def live_activity(name=DEFAULT_RANGE):
    if name not in RANGES:
        name = DEFAULT_RANGE
    key = f"admin:live-activity:v1:{name}"
    saved = cache.get(key)
    if saved is not None:
        return saved
    now = timezone.now()
    presence = tutor_presence_enabled()
    _, states = _status_data(_roster(now, presence))
    tutors = {state: n for state, _, n in states}
    start, labels, series, mixes = _timeline(name, now)
    period = {"created_at__gte": start, "created_at__lte": now}
    result = {
        "range": name,
        "range_name": RANGES[name][0],
        "checked_at": timezone.localtime(now).strftime("%H:%M:%S"),
        "tiles": _now_tiles(now, tutors, presence),
        "line": {"labels": labels, "series": series},
        "histograms": _histograms(start, now),
        "pies": [
            _pie("What students did", "Student activity in this period.", mixes["student"].most_common()),
            _pie("What tutors did", "Tutor activity in this period.", mixes["tutor"].most_common()),
            _pie(
                "Live class bookings",
                "Bookings made in this period, by where they stand now.",
                _grouped(_by_status(LiveClassBooking.objects.filter(**period)), BOOKING_GROUPS),
            ),
            _pie(
                "Video requests",
                "Videos asked for in this period, by where they stand now.",
                _grouped(_by_status(VideoRequest.objects.filter(**period)), VIDEO_GROUPS),
            ),
            _pie("Payments", "Courses, classes and videos ordered in this period.", _payments(start, now)),
            _pie(
                "Tutors right now",
                f"All {_tutors().count()} active tutors.",
                [(TUTOR_LABELS[state], n) for state, _, n in states],
            ),
        ],
        "stages": _stages(now),
        "feed": _feed(now, start),
        "airflow": _airflow(),
    }
    cache.set(key, result, CACHE_SECONDS)
    return result
