"""Every student by name, what they are doing now, and everything they did. For super admins only.

These are personal details, many of them of children. They are never cached, logged, measured or given to Airflow.
What a student wrote to support or to an assistant is not shown here, only that they wrote.
"""

import re
from datetime import datetime, timedelta

from django.core.cache import cache
from django.db import DatabaseError, connections
from django.db.models import Avg, Count, Max, OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone

from assistant_history.database import RUNTIME_ALIAS
from assistant_history.models import AssistantTurn
from student_support.models import StudentSupportTurn

from .library_models import LibraryResource
from .live_activity import STUDENT_SOURCES
from .math_activity_models import MathTutorActivity
from .models import Course, Enrollment, Lesson, LiveClassBooking, Payment, ResourceAsset, StudentRecord, VideoRequest
from .student_page_models import StudentPageView
from .student_pages import LABELS, ONLINE, OPENED
from .tutor_academic_models import TutorAcademicRecord

PER_PAGE = 25
EVENTS = 60
UUID_TEXT = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
SHOWS = ("all", "online")
Status = LiveClassBooking.Status


def _when(moment, now):
    local = timezone.localtime(moment)
    if local.date() == timezone.localdate(now):
        return f"{local:%H:%M}"
    return f"{local:%d %b, %H:%M}" if local.year == timezone.localtime(now).year else f"{local:%d %b %Y}"


def _long(start, end):
    minutes = int((end - start).total_seconds() // 60)
    if minutes < 1:
        return ""
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"


def _money(amount):
    return f"R{amount:,.2f}"


def _titles(views):
    """What each opened page or file is called. Something since deleted has no name."""
    wanted: dict[str, set[str]] = {}
    for view in views:
        if view.item:
            wanted.setdefault("course" if view.page == "checkout" else view.page, set()).add(view.item)
    names: dict[tuple[str, str], str] = {}
    lessons = {tuple(item.split("/", 1)) for item in wanted.get("lesson", ()) if "/" in item}
    if lessons:
        for course, slug, title, course_title in Lesson.objects.filter(
            module__course__slug__in={course for course, _ in lessons}, slug__in={slug for _, slug in lessons}
        ).values_list("module__course__slug", "slug", "title", "module__course__title"):
            names["lesson", f"{course}/{slug}"] = f"{title} ({course_title})"
    if "course" in wanted:
        for slug, title in Course.objects.filter(slug__in=wanted["course"]).values_list("slug", "title"):
            names["course", slug] = names["checkout", slug] = title
    files = wanted.get("file", set())
    numbers = {item for item in files if item.isdecimal()}
    if numbers:
        for pk, title in ResourceAsset.objects.filter(pk__in=numbers).values_list("pk", "title"):
            names["file", str(pk)] = title
    library = {item for item in files if UUID_TEXT.fullmatch(item)}
    if library:
        for key, title in LibraryResource.objects.filter(pk__in=library).values_list("pk", "title"):
            names["file", str(key)] = title
    for item in files - numbers - library:
        names["file", item] = item.replace("-", " ").capitalize()
    if "recording" in wanted:
        by_reference = {item.split("/", 1)[0]: item for item in wanted["recording"]}
        for reference, topic in LiveClassBooking.objects.filter(reference__in=by_reference).values_list(
            "reference", "topic"
        ):
            names["recording", by_reference[reference]] = topic
    if "video" in wanted:
        for reference, topic in VideoRequest.objects.filter(reference__in=wanted["video"]).values_list(
            "reference", "topic"
        ):
            names["video", reference] = topic
    return names


def _page_text(view, names):
    label = LABELS.get(view.page, LABELS["other"])
    name = names.get((view.page, view.item))
    return f"{label}: {name}" if name else label


def _latest_actions(students=None):
    """For each student, the time and name of the last thing the academy recorded."""
    latest: dict[int, tuple[datetime, str]] = {}
    for source in STUDENT_SOURCES:
        person = source.person or "pk"
        rows = source.model._default_manager.filter(**{f"{source.at}__isnull": False}, **source.filters).order_by()
        if students is not None:
            rows = rows.filter(**{f"{person}__in": students})
        for pk, at in rows.values(person).annotate(live_at=Max(source.at)).values_list(person, "live_at"):
            if pk not in latest or at > latest[pk][0]:
                latest[pk] = (at, source.label)
    return latest


def _now(now, students):
    """What these students are doing at this moment. Students who are not here are left out."""
    doing = {}
    views = {}
    for view in StudentPageView.objects.filter(student__in=students, last_seen_at__gte=now - ONLINE).order_by(
        "last_seen_at", "pk"
    ):
        views[view.student_id] = view
    names = _titles(views.values())
    for pk, view in views.items():
        doing[pk] = {
            "state": "online",
            "text": _page_text(view, names),
            "detail": f"For {long}" if (long := _long(view.opened_at, now)) else "Just now",
        }
    running = LiveClassBooking.objects.filter(
        student__in=students, status=Status.CONFIRMED, slot__starts_at__lte=now, slot__ends_at__gt=now
    ).select_related("slot__tutor", "academic_record")
    for booking in running:
        record = getattr(booking, "academic_record", None)
        joined = bool(record and record.zoom_joined_at)
        doing[booking.student_id] = {
            "state": "class",
            "text": f"{'In' if joined else 'Booked in'} a live class: {booking.topic}",
            "detail": f"With {booking.slot.tutor_display_name} until {timezone.localtime(booking.slot.ends_at):%H:%M}"
            + ("" if joined else ". Not seen on Zoom yet"),
        }
    return doing


def _marks(students):
    marks: dict[int, dict] = {}
    for row in (
        TutorAcademicRecord.objects.filter(booking__student__in=students, score__isnull=False)
        .order_by()
        .values("booking__student")
        .annotate(average=Avg("score"), n=Count("pk"))
    ):
        marks.setdefault(row["booking__student"], {})["classes"] = (round(row["average"]), row["n"])
    for row in (
        Enrollment.objects.filter(student__in=students, status__in=("active", "completed"))
        .order_by()
        .values("student")
        .annotate(average=Avg("progress_percent"), n=Count("pk"))
    ):
        marks.setdefault(row["student"], {})["courses"] = (round(row["average"]), row["n"])
    return marks


def _person(student):
    return {
        "name": " ".join(part for part in (student.first_name, student.last_name) if part) or "Name not recorded",
        "number": student.student_number or "",
        "email": student.email,
        "mobile": student.mobile,
        "grade": f"Teacher, {student.academic_level}" if student.is_teacher else student.academic_level,
        "curriculum": student.get_curriculum_display(),
    }


def _search(rows, text):
    for word in text.split()[:6]:
        found = Q()
        for field in ("first_name", "last_name", "student_number", "email", "mobile", "academic_level", "institution"):
            found |= Q(**{f"{field}__icontains": word})
        rows = rows.filter(found)
    return rows


def _here(now):
    """Everyone on the website or in a class that is running."""
    here = set(
        StudentPageView.objects.filter(last_seen_at__gte=now - ONLINE).values_list("student", flat=True).distinct()
    )
    running = LiveClassBooking.objects.filter(status=Status.CONFIRMED, slot__starts_at__lte=now, slot__ends_at__gt=now)
    return here | set(running.values_list("student", flat=True))


def live_students(text="", show="all", page=1):
    """One page of students: those here now first, then by their last activity."""
    now = timezone.now()
    here = _here(now)
    rows = _search(StudentRecord.objects.filter(is_active=True), text.strip())
    if show == "online":
        rows = rows.filter(pk__in=here)
    keys = list(rows.order_by("first_name", "last_name", "pk").values_list("pk", flat=True))
    latest = _latest_actions()
    newest = StudentPageView.objects.filter(student=OuterRef("pk")).order_by("-last_seen_at").values("last_seen_at")[:1]
    for pk, at in StudentRecord.objects.order_by().values_list("pk", Subquery(newest)):
        if at and (pk not in latest or at > latest[pk][0]):
            latest[pk] = (at, "Used the website")
    keys.sort(key=lambda pk: (pk in here, latest[pk][0].timestamp() if pk in latest else 0), reverse=True)
    pages = max(1, -(-len(keys) // PER_PAGE))
    page = max(1, min(page, pages))
    shown = keys[(page - 1) * PER_PAGE : page * PER_PAGE]
    students = StudentRecord.objects.in_bulk(shown)
    doing, marks = _now(now, shown), _marks(shown)
    result = []
    for pk in shown:
        if pk not in students:
            continue
        last = latest.get(pk)
        result.append(
            {
                **_person(students[pk]),
                "id": pk,
                "url": reverse("admin:amaris_live_student", args=[pk]),
                "now": doing.get(pk),
                "last": {"at": _when(last[0], now), "text": last[1]} if last else None,
                "marks": marks.get(pk, {}).get("classes"),
                "courses": marks.get(pk, {}).get("courses"),
            }
        )
    return {
        "checked_at": f"{timezone.localtime(now):%H:%M:%S}",
        "students": result,
        "found": len(keys),
        "here": len(here),
        "page": page,
        "pages": pages,
    }


def _assistant_times(student, before):
    """When the student asked the Amaris Assistant something, or None if its separate database does not answer."""
    if RUNTIME_ALIAS not in connections.databases:
        return []
    # The page asks every few seconds, so a database that is down is left alone for a while.
    if cache.get("live-students-assistant-down"):
        return None
    rows = AssistantTurn.objects.filter(profile__owner_id=student.supabase_user_id, created_at__lt=before)
    try:
        return list(rows.order_by("-created_at").values_list("created_at", flat=True)[: EVENTS + 1])
    except DatabaseError:
        cache.set("live-students-assistant-down", True, 300)
        return None


def _events(student, before, assistant):
    """Everything recorded about one student before a moment, as (time, kind, text, detail)."""

    def newest(rows, field):
        return rows.filter(**{f"{field}__lt": before}).order_by(f"-{field}")[: EVENTS + 1]

    found: list[tuple[datetime, str, str, str]] = []
    if student.created_at < before:
        found.append((student.created_at, "account", "Created an account", student.student_number or ""))

    views = list(newest(StudentPageView.objects.filter(student=student), "opened_at"))
    names = _titles(views)
    for view in views:
        long = "" if view.page in OPENED else _long(view.opened_at, view.last_seen_at)
        found.append((view.opened_at, "page", _page_text(view, names), long))

    bookings = LiveClassBooking.objects.filter(student=student).select_related("slot__tutor")
    for booking in newest(bookings, "created_at"):
        found.append(
            (
                booking.created_at,
                "class",
                f"Booked a live class: {booking.topic}",
                f"With {booking.slot.tutor_display_name} on {timezone.localtime(booking.slot.starts_at):%d %b, %H:%M}."
                f" Now: {booking.get_status_display().lower()}",
            )
        )
    for booking in newest(bookings, "gateway_verified_at"):
        found.append((booking.gateway_verified_at, "money", f"Paid for a live class: {booking.topic}",
                      _money(booking.amount)))  # fmt: skip
    records = TutorAcademicRecord.objects.filter(booking__student=student).select_related("booking")
    for record in newest(records, "zoom_joined_at"):
        found.append((record.zoom_joined_at, "class", f"Joined a class on Zoom: {record.booking.topic}", ""))
    for record in newest(records, "homework_submitted_at"):
        mark = f"Mark: {record.score}%" if record.score is not None else "Not marked yet"
        found.append((record.homework_submitted_at, "work", f"Handed in homework: {record.booking.topic}", mark))

    payments = Payment.objects.filter(student=student).select_related("course")
    for payment in newest(payments, "created_at"):
        found.append((payment.created_at, "money", f"Started a course order: {payment.course.title}",
                      f"{_money(payment.amount)}. Now: {payment.get_status_display().lower()}"))  # fmt: skip
    for payment in newest(payments, "gateway_verified_at"):
        found.append((payment.gateway_verified_at, "money", f"Paid for a course: {payment.course.title}",
                      _money(payment.amount)))  # fmt: skip
    enrolled = Enrollment.objects.filter(student=student).select_related("course", "last_lesson")
    for row in newest(enrolled, "enrolled_at"):
        found.append((row.enrolled_at, "work", f"Joined a course: {row.course.title}", ""))
    for row in newest(enrolled, "progress_updated_at"):
        lesson = f"{row.last_lesson.title}. " if row.last_lesson else ""
        found.append((row.progress_updated_at, "work", f"Worked on a course: {row.course.title}",
                      f"{lesson}{row.progress_percent}% done"))  # fmt: skip

    videos = VideoRequest.objects.filter(student=student)
    for video in newest(videos, "created_at"):
        found.append((video.created_at, "video", f"Asked for a video: {video.topic}",
                      f"Now: {video.get_status_display().lower()}"))  # fmt: skip
    for video in newest(videos, "gateway_verified_at"):
        found.append((video.gateway_verified_at, "money", f"Paid for a video: {video.topic}", _money(video.amount)))

    for activity in newest(MathTutorActivity.objects.filter(student=student), "started_at"):
        mark = (
            f"Mark: {activity.earned_marks} out of {activity.possible_marks}"
            if activity.earned_marks is not None
            else activity.get_status_display()
        )
        topic = activity.topic.replace("_", " ").replace("-", " ")
        found.append((activity.started_at, "work", f"Started an AI Tutor activity: {topic}", mark))
    for turn in newest(StudentSupportTurn.objects.filter(thread__student=student), "created_at"):
        found.append((turn.created_at, "message", f"Sent a {turn.get_kind_display().lower()}", ""))
    for at in assistant:
        found.append((at, "message", "Asked the Amaris Assistant a question", ""))

    found.sort(key=lambda row: row[0], reverse=True)
    return found


def student_progress(student, now):
    held = (
        LiveClassBooking.objects.filter(student=student, status__in=(Status.CONFIRMED, Status.COMPLETED))
        .select_related("slot__tutor", "academic_record")
        .order_by("-slot__starts_at")
    )
    classes = []
    for booking in held[:50]:
        record = getattr(booking, "academic_record", None)
        classes.append(
            {
                "at": _when(booking.slot.starts_at, now),
                "topic": booking.topic,
                "tutor": booking.slot.tutor_display_name,
                "attendance": record.get_attendance_display() if record and record.attendance else "",
                "homework": record.get_homework_display() if record and record.homework else "",
                "score": record.score if record else None,
                "coming": booking.slot.starts_at > now,
            }
        )
    courses = [
        {"title": row.course.title, "progress": row.progress_percent, "status": row.get_status_display()}
        for row in Enrollment.objects.filter(student=student).select_related("course").order_by("-enrolled_at")
    ]
    return classes, courses


def live_student(student, before=None):
    now = timezone.now()
    start = before or now + timedelta(seconds=1)
    assistant = _assistant_times(student, start)
    events = _events(student, start, assistant or [])
    # The next group starts before the last moment shown, so rows of that same moment stay together.
    shown = [event for event in events if event[0] >= events[EVENTS - 1][0]] if len(events) > EVENTS else events
    result = {
        "checked_at": f"{timezone.localtime(now):%H:%M:%S}",
        "events": [
            {
                "at": f"{timezone.localtime(at):%H:%M}",
                "day": f"{timezone.localtime(at):%A %d %B %Y}",
                "kind": kind,
                "text": text,
                "detail": detail,
            }
            for at, kind, text, detail in shown
        ],
        "more": shown[-1][0].isoformat() if len(events) > len(shown) else None,
        "assistant_missing": assistant is None,
    }
    if before:
        return result
    classes, courses = student_progress(student, now)
    last = max(
        (at for at in (_latest_actions([student.pk]).get(student.pk, (None,))[0], _last_seen(student)) if at),
        default=None,
    )
    marks = _marks([student.pk]).get(student.pk, {})
    return result | {
        "now": _now(now, [student.pk]).get(student.pk),
        "last": _when(last, now) if last else None,
        "marks": marks.get("classes"),
        "progress": marks.get("courses"),
        "classes": classes,
        "courses": courses,
    }


def _last_seen(student):
    return StudentPageView.objects.filter(student=student).aggregate(at=Max("last_seen_at"))["at"]
