"""Progress reports for parents, every two weeks.

Each report is worked out from the academy's own records for 14 days, Monday to Sunday, and then kept. Messages the
student wrote to support, to the assistant or in the complaint box are never in it, and the student's page says so.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import F, Min
from django.utils import timezone
from reportlab.graphics.shapes import Drawing, Rect
from reportlab.lib.pagesizes import A4
from reportlab.platypus import KeepTogether, SimpleDocTemplate, Spacer, Table, TableStyle

from content.math_activity_models import MathTutorActivity
from content.models import Lesson, LiveClassBooking, Payment, SiteSettings, StudentRecord, VideoRequest
from content.parent_report_models import ParentContact, ProgressReport, StudentActivity
from content.payment_models import Refund

from .official_letterhead import official_letterhead_email
from .parent_contacts import page_path, reports_enabled
from .pdf_letterhead import BLUE, CONTENT_WIDTH, HEIGHT, LINE, MARGIN, NAVY, _paragraph, pdf_letterhead

SAST = ZoneInfo("Africa/Johannesburg")
FIRST_PERIOD = date(2026, 12, 28)  # A Monday.
PERIOD = timedelta(days=14)
SEND_HOUR = 8  # On the Monday after the two weeks.
KEEP_ACTIVITY = timedelta(days=90)
Kind = StudentActivity.Kind
Status = LiveClassBooking.Status


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=SAST)


def _day(moment: datetime) -> str:
    return f"{timezone.localtime(moment, SAST):%a %d %b}"


def _moment(moment: datetime) -> str:
    return f"{timezone.localtime(moment, SAST):%a %d %b, %H:%M}"


def _class_row(booking: LiveClassBooking) -> dict:
    record = getattr(booking, "academic_record", None)
    return {
        "reference": booking.reference,
        "date": _moment(booking.slot.starts_at),
        "topic": booking.topic,
        "tutor": booking.slot.tutor_display_name,
        "attendance": record.get_attendance_display() if record and record.attendance else "",
        "homework": record.get_homework_display() if record and record.homework else "",
        "score": record.score if record else None,
    }


def _lesson_titles(items: set[str]) -> list[str]:
    pairs = [item.split("/", 1) for item in items if "/" in item]
    lessons = Lesson.objects.filter(
        module__course__slug__in={course for course, _ in pairs}, slug__in={lesson for _, lesson in pairs}
    ).select_related("module__course")
    return sorted(
        f"{lesson.module.course.title}: {lesson.title}"
        for lesson in lessons
        if f"{lesson.module.course.slug}/{lesson.slug}" in items
    )


def _payments(student: StudentRecord, start: datetime, end: datetime) -> list[dict]:
    period = {"student": student, "gateway_verified_at__gte": start, "gateway_verified_at__lt": end}
    rows = [
        (payment.gateway_verified_at, f"Course: {payment.course.title}", payment.amount)
        for payment in Payment.objects.filter(**period).select_related("course")
    ]
    rows += [
        (b.gateway_verified_at, f"Live class: {b.topic}", b.amount) for b in LiveClassBooking.objects.filter(**period)
    ]
    rows += [
        (v.gateway_verified_at, f"Topic video: {v.topic}", v.amount) for v in VideoRequest.objects.filter(**period)
    ]
    rows += [
        (refund.created_at, f"Refund for order {refund.order_reference}", -refund.amount)
        for refund in Refund.objects.filter(student=student, created_at__gte=start, created_at__lt=end)
    ]
    return [
        {"date": _day(moment), "label": label, "amount": str(amount)}
        for moment, label, amount in sorted(
            ((moment, label, amount) for moment, label, amount in rows if moment), key=lambda row: row[0]
        )
    ]


def report_figures(student: StudentRecord, first_day: date) -> dict:
    from content.student_views import verified_enrollments

    start, end = _midnight(first_day), _midnight(first_day + PERIOD)
    earlier = ProgressReport.objects.filter(student=student, period_start=first_day - PERIOD).first()
    before = earlier.figures if earlier else {}

    held = (
        LiveClassBooking.objects.filter(
            student=student, gateway_verified_at__isnull=False, status__in=(Status.CONFIRMED, Status.COMPLETED)
        )
        .select_related("slot__tutor", "academic_record")
        .order_by("slot__starts_at")
    )
    classes = [_class_row(booking) for booking in held.filter(slot__starts_at__gte=start, slot__starts_at__lt=end)]
    # Marks and homework often arrive after the report on the class has gone. They are in the next one.
    told = {row["reference"]: row for row in before.get("classes", [])}
    updates = [
        row
        for booking in held.filter(reference__in=told)
        if any(
            (row := _class_row(booking))[key] != told[row["reference"]][key]
            for key in ("attendance", "homework", "score")
        )
    ]
    scores = [row["score"] for row in [*classes, *updates] if row["score"] is not None]

    known = {row["slug"]: row["progress"] for row in before.get("courses", [])}
    courses = []
    for enrollment in verified_enrollments(student).select_related("course", "last_lesson").order_by("enrolled_at"):
        worked = enrollment.progress_updated_at
        courses.append(
            {
                "slug": enrollment.course.slug,
                "title": enrollment.course.title,
                "progress": enrollment.progress_percent,
                # Only known when the last report said where the student was, or they joined in these two weeks.
                "before": known.get(enrollment.course.slug, 0 if enrollment.enrolled_at >= start else None),
                "last_lesson": enrollment.last_lesson.title if enrollment.last_lesson else "",
                "last_worked": _day(worked) if worked else "",
            }
        )

    activity = StudentActivity.objects.filter(student=student, day__gte=first_day, day__lt=first_day + PERIOD)
    opened: dict[str, set[str]] = {kind: set() for kind in Kind.values}
    days = set()
    for day, kind, item in activity.values_list("day", "kind", "item"):
        days.add(day)
        opened[kind].add(item)
    counted_from = StudentActivity.objects.aggregate(first=Min("day"))["first"]

    marked = MathTutorActivity.objects.filter(
        student=student, status=MathTutorActivity.Status.FINAL, marked_at__gte=start, marked_at__lt=end
    ).order_by("marked_at")
    videos = VideoRequest.objects.filter(student=student, gateway_verified_at__isnull=False).exclude(
        status=VideoRequest.Status.CANCELLED
    )
    return {
        "from": first_day.isoformat(),
        "to": (first_day + PERIOD - timedelta(days=1)).isoformat(),
        "days_used": len(days),
        "days_counted_from": counted_from.isoformat() if counted_from and counted_from > first_day else "",
        "classes": classes,
        "attended": sum(row["attendance"] == "Attended" for row in classes),
        "updates": updates,
        "average_score": round(sum(scores) / len(scores)) if scores else None,
        "homework": held.filter(
            academic_record__homework_submitted_at__gte=start, academic_record__homework_submitted_at__lt=end
        ).count(),
        "courses": courses,
        "lessons": _lesson_titles(opened[Kind.LESSON]),
        "files_opened": len(opened[Kind.FILE]),
        "recordings_opened": len(opened[Kind.RECORDING]),
        "videos_opened": len(opened[Kind.VIDEO]),
        "ai_tutor": [
            {
                "date": _day(row.marked_at),
                "topic": row.topic.replace("_", " ").replace("-", " ").capitalize(),
                "marks": f"{row.earned_marks} out of {row.possible_marks}",
            }
            for row in marked
            if row.marked_at
        ],
        "videos": [
            {"topic": video.topic, "status": video.get_status_display()}
            for video in (
                videos.filter(gateway_verified_at__gte=start, gateway_verified_at__lt=end)
                | videos.filter(video_ready_at__gte=start, video_ready_at__lt=end)
            ).order_by("created_at")
        ],
        "payments": _payments(student, start, end),
        "coming": [
            {"date": _moment(booking.slot.starts_at), "topic": booking.topic, "tutor": booking.slot.tutor_display_name}
            for booking in held.filter(
                status=Status.CONFIRMED, slot__starts_at__gte=end, slot__starts_at__lt=end + PERIOD
            )
        ],
    }


def latest_period(now: datetime | None = None) -> date | None:
    """The first day of the last two weeks whose report is due, or None before the first."""
    due = timezone.localtime(now or timezone.now(), SAST) - PERIOD - timedelta(hours=SEND_HOUR)
    periods = (due.date() - FIRST_PERIOD) // PERIOD
    return FIRST_PERIOD + periods * PERIOD if periods >= 0 else None


def _send_time(first_day: date) -> datetime:
    return _midnight(first_day + PERIOD).replace(hour=SEND_HOUR)


def ready_to_send():
    """Reports whose student is active and whose parent agreed before the report was written, and still agrees."""
    return ProgressReport.objects.filter(
        emailed_at=None,
        student__is_active=True,
        student__parent_contact__status=ParentContact.Status.CONFIRMED,
        student__parent_contact__confirmed_at__lte=F("created_at"),
    )


def create_due_reports(now: datetime | None = None) -> int:
    """Write the latest report for every student whose parent agreed. Safe to run at any time."""
    first_day = latest_period(now)
    if first_day is None or not reports_enabled():
        return 0
    students = StudentRecord.objects.filter(
        is_active=True,
        parent_contact__status=ParentContact.Status.CONFIRMED,
        parent_contact__confirmed_at__lt=_send_time(first_day),
    ).exclude(progress_reports__period_start=first_day)
    created = 0
    for student in students.iterator():
        _, new = ProgressReport.objects.get_or_create(
            student=student, period_start=first_day, defaults={"figures": report_figures(student, first_day)}
        )
        created += new
    return created


def forget_old_activity() -> None:
    StudentActivity.objects.filter(day__lt=timezone.localdate() - KEEP_ACTIVITY).delete()


def period_text(figures: dict) -> str:
    first, last = date.fromisoformat(figures["from"]), date.fromisoformat(figures["to"])
    return f"{first.day} {first:%B %Y} to {last.day} {last:%B %Y}"


def _rand(amount: str) -> str:
    value = Decimal(amount)
    return f"{'-' if value < 0 else ''}R {abs(value):,.2f}".replace(",", " ").replace(" ", "\u00a0")


def summary(figures: dict) -> list[tuple[str, str]]:
    used = f"{figures['days_used']} of 14"
    if figures["days_counted_from"]:
        first = date.fromisoformat(figures["days_counted_from"])
        used = f"{figures['days_used']} (counted from {first.day} {first:%B})"
    rows = [("Days on the website", used)]
    if figures["classes"]:
        rows.append(("Live classes attended", f"{figures['attended']} of {len(figures['classes'])}"))
    else:
        rows.append(("Live classes", "None booked"))
    if figures["average_score"] is not None:
        rows.append(("Average class mark", f"{figures['average_score']}%"))
    rows += [("Homework handed in", str(figures["homework"])), ("Lessons opened", str(len(figures["lessons"])))]
    for label, key in (
        ("Study files opened", "files_opened"),
        ("Class recordings opened", "recordings_opened"),
        ("Topic videos opened", "videos_opened"),
    ):
        if figures[key]:
            rows.append((label, str(figures[key])))
    if figures["ai_tutor"]:
        rows.append(("AI Tutor activities marked", str(len(figures["ai_tutor"]))))
    return rows


def was_active(figures: dict) -> bool:
    return bool(figures["days_used"] or figures["classes"] or figures["homework"] or figures["ai_tutor"])


def _opening(student: StudentRecord, figures: dict) -> str:
    if was_active(figures):
        return f"This is what {student.first_name} did at Amaris Mathematics Academy in these two weeks."
    return f"{student.first_name} did not use the Amaris website in these two weeks and had no live classes."


def _bar(percent: int) -> Drawing:
    width, drawing = CONTENT_WIDTH * 0.2 - 12, Drawing(CONTENT_WIDTH * 0.2 - 12, 10)
    drawing.add(Rect(0, 1, width, 7, rx=3, ry=3, fillColor=LINE, strokeColor=None))
    if percent:
        drawing.add(Rect(0, 1, max(width * percent / 100, 6), 7, rx=3, ry=3, fillColor=BLUE, strokeColor=None))
    return drawing


def _table(headings: list[str], rows: list[list], widths: list[float]) -> Table:
    def cell(value, **style):
        return value if isinstance(value, Drawing) else _paragraph(value, size=8, **style)

    table = Table(
        [[cell(text, color=NAVY, bold=True) for text in headings], *[[cell(value) for value in row] for row in rows]],
        colWidths=[CONTENT_WIDTH * width for width in widths],
        repeatRows=1,
    )
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE)]))
    return table


def _progress(row: dict) -> str:
    if row["before"] is None or row["progress"] <= row["before"]:
        return f"{row['progress']}%"
    return f"{row['progress']}% (up {row['progress'] - row['before']})"


def _class_table(rows: list[dict]) -> Table:
    return _table(
        ["Class", "Topic", "Tutor", "Attendance", "Homework", "Mark"],
        [
            [
                row["date"],
                row["topic"],
                row["tutor"],
                row["attendance"] or "Not recorded yet",
                row["homework"] or "None",
                "" if row["score"] is None else f"{row['score']}%",
            ]
            for row in rows
        ],
        [0.17, 0.26, 0.18, 0.14, 0.16, 0.09],
    )


def _sections(figures: dict) -> list[tuple[str, Table]]:
    sections = [
        ("Live classes", figures["classes"], _class_table),
        ("New results for earlier classes", figures["updates"], _class_table),
        (
            "Courses",
            figures["courses"],
            lambda rows: _table(
                ["Course", "", "Finished", "Last lesson", "Last worked on"],
                [
                    [
                        row["title"],
                        _bar(row["progress"]),
                        _progress(row),
                        row["last_lesson"] or "-",
                        row["last_worked"] or "-",
                    ]
                    for row in rows
                ],
                [0.27, 0.2, 0.16, 0.22, 0.15],
            ),
        ),
        (
            "Lessons opened",
            figures["lessons"],
            lambda rows: _table(["Course and lesson"], [[row] for row in rows], [1]),
        ),
        (
            "AI Tutor activities",
            figures["ai_tutor"],
            lambda rows: _table(
                ["Marked on", "Topic", "Marks"], [[r["date"], r["topic"], r["marks"]] for r in rows], [0.2, 0.6, 0.2]
            ),
        ),
        (
            "Topic videos asked for",
            figures["videos"],
            lambda rows: _table(["Topic", "Stage"], [[row["topic"], row["status"]] for row in rows], [0.7, 0.3]),
        ),
        (
            "Payments",
            figures["payments"],
            lambda rows: _table(
                ["Date", "For", "Amount"], [[r["date"], r["label"], _rand(r["amount"])] for r in rows], [0.2, 0.6, 0.2]
            ),
        ),
        (
            "Live classes in the next two weeks",
            figures["coming"],
            lambda rows: _table(
                ["When", "Topic", "Tutor"], [[r["date"], r["topic"], r["tutor"]] for r in rows], [0.25, 0.45, 0.3]
            ),
        ),
    ]
    return [(heading, build(rows)) for heading, rows, build in sections if rows]


def report_filename(report: ProgressReport) -> str:
    return f"Amaris-progress-report-{report.period_start:%Y-%m-%d}.pdf"


def report_pdf(report: ProgressReport) -> bytes:
    student, figures = report.student, report.figures
    title = "Student progress report"
    site = SiteSettings.objects.first() or SiteSettings()
    letterhead, body_top = pdf_letterhead(site, label="Report", title=title, reference=report.reference)
    details = [
        ("Student", f"{student.first_name} {student.last_name}"),
        ("Student number", student.student_number or "-"),
    ]
    if student.academic_level:
        details.append(("Grade or level", student.academic_level))
    story = [
        _paragraph(title, size=16, color=NAVY, bold=True),
        Spacer(1, 4),
        _paragraph(period_text(figures), size=10, color=BLUE, bold=True),
        Spacer(1, 8),
        *[_paragraph(f"{label}: {value}") for label, value in details],
        Spacer(1, 8),
        _paragraph(_opening(student, figures)),
        Spacer(1, 10),
        _table(["Summary", ""], [list(row) for row in summary(figures)], [0.6, 0.4]),
    ]
    for heading, table in _sections(figures):
        title_line = [Spacer(1, 16), _paragraph(heading, size=11, color=NAVY, bold=True), Spacer(1, 6)]
        story += [KeepTogether([*title_line, table])] if len(table._cellvalues) <= 8 else [*title_line, table]
    story += [
        Spacer(1, 16),
        _paragraph(
            "Times are South African. A day on the website is a day the student opened their private pages. "
            "Messages the student sent to our support team are private and are not in this report.",
            size=7.5,
        ),
    ]
    buffer = BytesIO()
    SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=HEIGHT - body_top, bottomMargin=76
    ).build(story, onFirstPage=letterhead, onLaterPages=letterhead)
    return buffer.getvalue()


def report_email(report: ProgressReport, contact: ParentContact):
    student, figures = report.student, report.figures
    site = str(getattr(settings, "PUBLIC_SITE_URL", "") or "").rstrip("/")
    message = official_letterhead_email(
        subject=f"{student.first_name}'s progress report: {period_text(figures)}",
        heading=f"{student.first_name}'s progress report",
        body_lines=[
            f"Dear {contact.name or 'parent'},",
            f"{_opening(student, figures)} The report covers {period_text(figures)}.",
            "",
            *[f"{label}: {value}" for label, value in summary(figures)],
            "",
            "The attached PDF has the full report. The next one comes in two weeks.",
            "Questions about the report? Please contact the academy.",
            f"To stop these reports, open {site}{page_path(contact)}",
        ],
        reference=report.reference,
        to=[contact.email],
    )
    message.attach(report_filename(report), report_pdf(report), "application/pdf")
    return message


def send_report(report: ProgressReport, contact: ParentContact) -> None:
    if report_email(report, contact).send(fail_silently=False) != 1:
        raise OSError("The mail provider did not accept the progress report.")
