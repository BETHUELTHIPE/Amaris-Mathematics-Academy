"""Read-only summaries of durable student workflow state, not an event log."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Model
from django.http import Http404, HttpResponseBadRequest, HttpResponseNotAllowed
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone

from ops.shared_airflow.workflow_catalog import add_stage_totals, evidence, steps

from .library_models import LibraryResource
from .models import Enrollment, LiveClassBooking, Payment, StudentRecord, VideoRequest
from .payment_models import Invoice, NotificationOutbox
from .services.course_entitlement import verified_course_purchase
from .services.video_request_access import playback_is_enabled
from .tutor_academic_models import TutorAcademicRecord

REFRESH_SECONDS = 15
PREVIEW_ROWS = 3
DETAIL_ROWS = 30


def marker(label, at=None):
    return (label, at)


def account_state(row):
    return ("Active profile" if row.is_active else "Inactive profile", (marker("Profile created", row.created_at),))


def booking_state(row):
    return (
        row.get_status_display(),
        (
            (
                marker("Payment verified", row.gateway_verified_at)
                if row.gateway_verified_at
                else marker("Payment not verified")
            ),
            marker("Scheduled class", row.slot.starts_at),
            marker("Invoice number issued" if row.invoice_number else "No invoice number"),
            (
                marker("Student confirmation sent", row.confirmation_sent_at)
                if row.confirmation_sent_at
                else marker("No student confirmation recorded")
            ),
            marker("Reminder sent", row.reminder_sent_at) if row.reminder_sent_at else marker("No reminder recorded"),
        ),
    )


def checkout_state(row):
    verified = row.status == Payment.Status.PAID and row.gateway_verified_at is not None and row.amount > 0
    return (
        row.get_status_display(),
        (
            marker("Payment verified", row.gateway_verified_at) if verified else marker("No current verified payment"),
            marker("Enrollment linked" if row.enrollment_id else "No enrollment linked"),
        ),
    )


def learning_state(row):
    eligible = row.has_verified_purchase and row.status in (Enrollment.Status.ACTIVE, Enrollment.Status.COMPLETED)
    return (
        row.get_status_display(),
        (
            marker("Paid course access enabled" if eligible else "Paid course access not enabled"),
            marker(f"{row.progress_percent}% recorded progress", row.progress_updated_at),
            marker("Completed", row.completed_at) if row.completed_at else marker("No completion recorded"),
        ),
    )


def invoice_state(row):
    return (
        "PDF archived" if row.pdf_generated_at else "PDF not recorded",
        (marker("Invoice issued", row.issued_at),),
    )


def notification_state(row):
    return (row.get_status_display(), (marker("Outbox created", row.created_at),))


def academic_state(row):
    return (
        row.get_attendance_display() or "Attendance not recorded",
        (
            marker("Zoom join recorded", row.zoom_joined_at) if row.zoom_joined_at else marker("No Zoom join recorded"),
            marker(row.get_homework_display() or "Homework not recorded", row.homework_submitted_at),
            (
                marker("Primary file recorded", row.homework_primary_at)
                if row.homework_primary_at
                else marker("No primary file recorded")
            ),
            (
                marker("Backup recorded", row.homework_backup_at)
                if row.homework_backup_at
                else marker("No backup recorded")
            ),
        ),
    )


def video_state(row):
    return (
        row.get_status_display(),
        (
            (
                marker("Payment verified", row.gateway_verified_at)
                if row.gateway_verified_at
                else marker("Payment not verified")
            ),
            marker("Tutor assigned" if row.assigned_tutor_id else "No tutor assigned"),
            marker("Video reference recorded" if row.video_external_id.strip() else "No video reference recorded"),
            (
                marker("Marked ready", row.video_ready_at)
                if row.status == VideoRequest.Status.READY and row.video_ready_at
                else marker("No ready timestamp recorded")
            ),
            marker("Playback enabled for requester" if playback_is_enabled(row) else "Playback not enabled"),
            (
                marker("Ready notice sent", row.ready_notification_sent_at)
                if row.ready_notification_sent_at
                else marker("No ready notice recorded")
            ),
        ),
    )


def library_state(row):
    return (
        "Published" if row.is_published else "Unpublished",
        (marker(row.get_resource_type_display()),),
    )


def student_steps(stream, row):
    e = evidence
    if stream == "accounts":
        signals = [e(True, at=row.created_at), e(row.is_active, "Profile is inactive" if not row.is_active else "")]
    elif stream == "bookings":
        paid = bool(row.gateway_verified_at and row.amount > 0)
        review = row.status == LiveClassBooking.Status.PAYMENT_REVIEW
        closed = row.status in (
            LiveClassBooking.Status.CANCELLED,
            LiveClassBooking.Status.EXPIRED,
            LiveClassBooking.Status.DECLINED,
        )
        confirmed = row.status in (LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED) and paid
        signals = [
            e(True),
            e(
                paid,
                "Payment requires review" if review else "" if paid else "Payment not verified",
                row.gateway_verified_at,
                attention=review,
            ),
            e(confirmed, row.get_status_display(), row.slot.starts_at, applicable=not closed),
            e(bool(row.invoice_number), applicable=not closed),
            e(bool(row.confirmation_sent_at), at=row.confirmation_sent_at, applicable=not closed),
            e(bool(row.reminder_sent_at), at=row.reminder_sent_at, applicable=not closed),
        ]
    elif stream == "course-orders":
        paid = row.status == Payment.Status.PAID and row.gateway_verified_at and row.amount > 0
        signals = [
            e(True),
            e(
                paid,
                "" if paid else "No current verified payment",
                row.gateway_verified_at,
                attention=row.status in (Payment.Status.FAILED, Payment.Status.REFUNDED),
            ),
            e(bool(row.enrollment_id)),
        ]
    elif stream == "course-progress":
        enabled = row.has_verified_purchase and row.status in (Enrollment.Status.ACTIVE, Enrollment.Status.COMPLETED)
        signals = [
            e(True),
            e(enabled, "Paid course access enabled" if enabled else "Paid course access not enabled"),
            e(bool(row.progress_updated_at), f"{row.progress_percent}% recorded progress", row.progress_updated_at),
            e(bool(row.completed_at) and enabled, at=row.completed_at),
        ]
    elif stream == "videos":
        ready = row.status == VideoRequest.Status.READY and bool(row.video_ready_at)
        playable = playback_is_enabled(row)
        review = row.status == VideoRequest.Status.PAYMENT_REVIEW
        signals = [
            e(True),
            e(bool(row.gateway_verified_at and row.amount > 0), attention=review, at=row.gateway_verified_at),
            e(bool(row.assigned_tutor_id)),
            e(bool(row.video_external_id.strip())),
            e(ready, at=row.video_ready_at),
            e(
                playable,
                "Playback enabled for requester" if playable else "Playback not enabled",
                attention=ready and not playable,
            ),
            e(bool(row.ready_notification_sent_at), at=row.ready_notification_sent_at),
        ]
    elif stream == "academic":
        signals = [
            e(True),
            e(
                bool(row.zoom_joined_at),
                "Zoom join recorded" if row.zoom_joined_at else "No Zoom join recorded",
                row.zoom_joined_at,
            ),
            e(bool(row.homework_submitted_at), row.get_homework_display(), row.homework_submitted_at),
            e(bool(row.homework_primary_at), at=row.homework_primary_at),
            e(
                bool(row.homework_backup_at),
                "" if row.homework_backup_at else "No backup recorded",
                row.homework_backup_at,
            ),
        ]
    elif stream == "invoices":
        signals = [e(True, at=row.issued_at), e(bool(row.pdf_generated_at), at=row.pdf_generated_at)]
    elif stream == "notifications":
        signals = [
            e(True, at=row.created_at),
            e(row.status == "sent", row.get_status_display(), attention=row.status == "failed"),
        ]
    elif stream == "library":
        signals = [e(True, row.get_resource_type_display()), e(row.is_published)]
    else:
        raise ValueError("Unrecognized student workflow")
    return steps("student", stream, signals)


@dataclass(frozen=True)
class Tracker:
    slug: str
    title: str
    model: type[Model]
    fields: tuple[str, ...]
    label: Callable
    state: Callable
    student_path: str = ""

    def queryset(self, student_id=None):
        selected = list(self.fields) + ["updated_at"]
        if self.student_path:
            related = self.student_path.replace(".", "__") + "__"
            selected += [related + "first_name", related + "last_name"]
        joins = {field.rsplit("__", 1)[0] for field in selected if "__" in field}
        records = self.model._default_manager.only(*selected).order_by("-updated_at", "-pk")
        if student_id is not None:
            key = "pk" if self.model is StudentRecord else self.student_path.replace(".", "__") + "_id"
            records = records.filter(**{key: student_id})
        if self.model is Enrollment:
            records = records.annotate(has_verified_purchase=verified_course_purchase())
        return records.select_related(*sorted(joins)) if joins else records

    def row(self, record):
        subject = record
        for part in self.student_path.split(".") if self.student_path else ():
            subject = getattr(subject, part)
        student = ""
        student_url = ""
        if subject is not None and (self.student_path or self.model is StudentRecord):
            student = " ".join(filter(None, (subject.first_name, subject.last_name))) or "Name not recorded"
            student_url = reverse("admin:amaris_student_workflows") + "?" + urlencode({"student": subject.pk})
        status, milestones = self.state(record)
        return {
            "label": self.label(record),
            "student": student,
            "student_url": student_url,
            "status": status,
            "milestones": milestones,
            "steps": student_steps(self.slug, record),
            "updated": record.updated_at,
            "record_url": reverse(f"admin:content_{self.model._meta.model_name}_change", args=[record.pk]),
        }


TRACKERS = (
    Tracker(
        "accounts",
        "Student profiles",
        StudentRecord,
        ("first_name", "last_name", "is_active", "created_at"),
        lambda r: f"Profile #{r.pk}",
        account_state,
    ),
    Tracker(
        "bookings",
        "Class bookings and reminders",
        LiveClassBooking,
        (
            "reference",
            "status",
            "amount",
            "slot__starts_at",
            "gateway_verified_at",
            "invoice_number",
            "confirmation_sent_at",
            "reminder_sent_at",
        ),
        lambda r: r.reference,
        booking_state,
        "student",
    ),
    Tracker(
        "course-orders",
        "Course checkout and payments",
        Payment,
        ("reference", "status", "gateway_verified_at", "enrollment", "amount"),
        lambda r: r.reference,
        checkout_state,
        "student",
    ),
    Tracker(
        "course-progress",
        "Course access and lesson progress",
        Enrollment,
        ("course__title", "status", "progress_percent", "progress_updated_at", "completed_at"),
        lambda r: r.course.title,
        learning_state,
        "student",
    ),
    Tracker(
        "videos",
        "Requested videos",
        VideoRequest,
        (
            "reference",
            "ticket_number",
            "status",
            "gateway_verified_at",
            "assigned_tutor",
            "amount",
            "video_provider",
            "video_external_id",
            "video_ready_at",
            "ready_notification_sent_at",
        ),
        lambda r: r.ticket_number or r.reference,
        video_state,
        "student",
    ),
    Tracker(
        "academic",
        "Attendance and homework",
        TutorAcademicRecord,
        (
            "booking__reference",
            "attendance",
            "homework",
            "homework_submitted_at",
            "zoom_joined_at",
            "homework_primary_at",
            "homework_backup_at",
        ),
        lambda r: r.booking.reference,
        academic_state,
        "booking.student",
    ),
    Tracker(
        "invoices",
        "Course invoices",
        Invoice,
        ("invoice_number", "issued_at", "pdf_generated_at"),
        lambda r: r.invoice_number,
        invoice_state,
        "student",
    ),
    Tracker(
        "notifications",
        "Course payment notifications",
        NotificationOutbox,
        ("payment__reference", "created_at", "status"),
        lambda r: r.payment.reference,
        notification_state,
        "payment.student",
    ),
    Tracker(
        "library",
        "Library publication",
        LibraryResource,
        ("title", "resource_type", "is_published"),
        lambda r: r.title,
        library_state,
    ),
)


def render_student_workflows(site, request, stream=None, *, airflow_ui_url=""):
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])
    active = next((tracker for tracker in TRACKERS if tracker.slug == stream), None)
    if stream and active is None:
        raise Http404
    base_url = reverse("admin:amaris_student_workflows")
    student_filter = request.GET.get("student", "").strip()
    student_id = None
    if student_filter:
        if not re.fullmatch(r"[1-9][0-9]{0,18}", student_filter) or int(student_filter) > 2**63 - 1:
            return HttpResponseBadRequest("Enter a positive student profile ID.")
        student_id = int(student_filter)
    scoped = tuple(t for t in TRACKERS if t.student_path or t.model is StudentRecord)
    if student_id is not None and active and active not in scoped:
        raise Http404
    student_query = urlencode({"student": student_id}) if student_id is not None else ""
    suffix = "?" + student_query if student_query else ""
    page = None
    if active:
        page = Paginator(active.queryset(student_id), DETAIL_ROWS).get_page(request.GET.get("page", "1"))
    sections = []
    for tracker in (active,) if active else (scoped if student_id is not None else TRACKERS):
        sections.append(
            {
                "title": tracker.title,
                "slug": tracker.slug,
                "url": reverse("admin:amaris_student_workflow_detail", args=[tracker.slug]) + suffix,
                "rows": [
                    tracker.row(record)
                    for record in (page if page is not None else tracker.queryset(student_id)[:PREVIEW_ROWS])
                ],
            }
        )
    # Poll the exact page, never copy unbounded or unexpected query parameters into the refresh URL.
    poll_query = {"fragment": "1"}
    if student_id is not None:
        poll_query["student"] = str(student_id)
    if page is not None:
        poll_query["page"] = str(page.number)
    request.current_app = site.name
    fragment = request.GET.get("fragment") == "1"
    response = TemplateResponse(
        request,
        "admin/amaris_student_workflow_fragment.html" if fragment else "admin/amaris_student_workflows.html",
        {
            **({} if fragment else site.each_context(request)),
            "title": active.title if active else "Student workflow trackers",
            "sections": add_stage_totals(sections),
            "overview_url": base_url + suffix,
            "unfiltered_url": base_url,
            "student_id": student_id,
            "student_query": student_query,
            "airflow_ui_url": airflow_ui_url,
            "preview_limit": PREVIEW_ROWS,
            "detail": active is not None,
            "page_obj": page,
            "observed_at": timezone.localtime(),
            "poll_url": "?" + urlencode(poll_query),
            "refresh_seconds": REFRESH_SECONDS,
        },
    )
    if fragment:
        response["X-Amaris-Workflow-Fragment"] = "1"
    return response
