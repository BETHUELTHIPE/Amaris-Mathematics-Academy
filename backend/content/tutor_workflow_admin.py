"""Superuser read model for Amaris tutor operations."""

from collections.abc import Callable
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db.models import Count, Exists, F, OuterRef, Q
from django.db.models.functions import TruncDate
from django.http import HttpResponseNotAllowed
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone

from ops.shared_airflow.workflow_catalog import add_stage_totals, evidence, steps

from .library_models import LibraryResource
from .models import LiveClassBooking, TutorAvailabilitySlot, VideoAsset, VideoRequest
from .services.video_request_access import playback_is_enabled
from .tutor_academic_models import TutorAcademicRecord
from .tutor_finance_models import TutorCourseAssignment, TutorEarning, TutorPayout
from .tutor_personnel_models import TutorPersonnelRecord
from .tutor_views import TUTOR_GROUP
from .zoom_attendance_views import tutor_presence_enabled

STATES = (
    ("present", "Zoom host join recorded"),
    ("scheduled", "Scheduled, presence not confirmed"),
    ("idle", "No current booked session"),
)


def _tutors():
    return get_user_model().objects.filter(groups__name=TUTOR_GROUP, is_active=True)


def _roster(now, presence_enabled):
    booked = LiveClassBooking.objects.filter(
        slot__tutor_id=OuterRef("pk"),
        slot__starts_at__lte=now,
        slot__ends_at__gt=now,
        status=LiveClassBooking.Status.CONFIRMED,
        gateway_verified_at__isnull=False,
        amount__gt=0,
    )
    present = booked.filter(
        tutor_zoom_presence__tutor_id=F("slot__tutor_id"),
        tutor_zoom_presence__present=True,
        tutor_zoom_presence__changed_at__lte=now,
    )
    if not presence_enabled:
        present = present.none()
    return _tutors().annotate(has_booking=Exists(booked), host_present=Exists(present))


def _status_data(roster):
    counts = roster.aggregate(
        total=Count("pk"),
        present=Count("pk", filter=Q(host_present=True)),
        scheduled=Count("pk", filter=Q(has_booking=True, host_present=False)),
        idle=Count("pk", filter=Q(has_booking=False)),
    )
    return counts["total"], [(key, label, counts[key]) for key, label in STATES]


def _weekly_uploads(now):
    local_day = timezone.localdate(now)
    first_day = local_day - timedelta(days=6)
    data = (
        VideoAsset.objects.filter(submitted_by__in=_tutors(), created_at__date__gte=first_day, created_at__lte=now)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(total=Count("pk"))
        .order_by("day")
    )
    counts = {row["day"]: row["total"] for row in data}
    days = [(first_day + timedelta(days=i)) for i in range(7)]
    return [(d, counts.get(d, 0)) for d in days]


def tutor_live_steps(tutor, presence_enabled):
    return steps(
        "tutor",
        "live-classes",
        [
            evidence(True),
            evidence(tutor.has_booking),
            evidence(
                tutor.host_present,
                "Last matching host signal; not a guarantee of ongoing teaching",
                applicable=presence_enabled and tutor.has_booking,
            ),
        ],
    )


def tutor_steps(stream, row, now):
    e = evidence
    if stream == "availability":
        signals = [e(True, at=row.starts_at), e(row.is_active, "Slot is closed" if not row.is_active else "")]
    elif stream == "bookings":
        verified = bool(row.gateway_verified_at and row.amount > 0)
        signals = [
            e(True),
            e(verified, at=row.gateway_verified_at, attention=row.status == LiveClassBooking.Status.PAYMENT_REVIEW),
            e(
                verified and row.status in (LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED),
                at=row.slot.starts_at,
            ),
            e(verified and row.status == LiveClassBooking.Status.COMPLETED),
        ]
    elif stream == "lesson-videos":
        signals = [
            e(True, at=row.created_at),
            e(row.is_published),
            e(row.is_published and (row.publish_at is None or row.publish_at <= now), at=row.publish_at),
        ]
    elif stream == "requested-videos":
        ready = row.status == VideoRequest.Status.READY and bool(row.video_ready_at)
        playable = playback_is_enabled(row)
        signals = [
            e(True),
            e(bool(row.video_external_id.strip())),
            e(ready, at=row.video_ready_at),
            e(playable, attention=ready and not playable),
        ]
    elif stream == "academic":
        signals = [
            e(True),
            e(bool(row.attendance), row.get_attendance_display(), attention=row.attendance == "missed"),
            e(row.homework == "submitted", row.get_homework_display()),
            e(bool(row.homework_backup_at), at=row.homework_backup_at),
        ]
    elif stream == "library":
        signals = [e(True), e(row.is_published)]
    elif stream == "assignments":
        signals = [e(True), e(row.is_active)]
    elif stream == "personnel":
        responded = row.status in ("accepted", "submitted", "approved", "declined")
        signals = [
            e(True, at=row.created_at),
            e(responded),
            e(row.status == "approved", row.get_status_display(), attention=row.status == "declined"),
        ]
    elif stream == "earnings":
        reversed_earning = row.state == TutorEarning.State.REVERSED
        signals = [
            e(True),
            e(row.state in (TutorEarning.State.READY, TutorEarning.State.PAID), attention=reversed_earning),
            e(row.state == TutorEarning.State.PAID, applicable=not reversed_earning),
        ]
    elif stream == "payouts":
        paid = row.state == TutorPayout.State.PAID
        signals = [
            e(True),
            e(paid, attention=row.state == TutorPayout.State.FAILED),
            e(paid and bool(row.receipt_emailed_at), at=row.receipt_emailed_at),
        ]
    else:
        raise ValueError("Unrecognized tutor workflow")
    return steps("tutor", stream, signals)


def _recent_streams(now, limit=4):
    tutor_ids = _tutors().values("pk")
    sources: tuple[tuple[str, str, Any, str, str, tuple[str, ...], Callable], ...] = (
        (
            "availability",
            "Availability",
            TutorAvailabilitySlot,
            "tutor",
            "updated_at",
            ("starts_at", "is_active"),
            lambda r: ("Open slot" if r.is_active else "Closed slot", "Availability slot"),
        ),
        (
            "bookings",
            "Current and recent bookings",
            LiveClassBooking,
            "slot__tutor",
            "updated_at",
            ("reference", "status", "amount", "gateway_verified_at", "slot__starts_at"),
            lambda r: (r.get_status_display(), r.reference),
        ),
        (
            "lesson-videos",
            "Lesson video uploads",
            VideoAsset,
            "submitted_by",
            "created_at",
            ("title", "is_published", "publish_at"),
            lambda r: (
                (
                    "Published"
                    if r.is_published and (r.publish_at is None or r.publish_at <= now)
                    else "Scheduled publication" if r.is_published else "Awaiting publication"
                ),
                r.title,
            ),
        ),
        (
            "requested-videos",
            "Requested video fulfilment",
            VideoRequest,
            "assigned_tutor",
            "updated_at",
            (
                "reference",
                "ticket_number",
                "status",
                "amount",
                "gateway_verified_at",
                "video_ready_at",
                "video_external_id",
                "video_provider",
            ),
            lambda r: (r.get_status_display(), r.ticket_number or r.reference),
        ),
        (
            "academic",
            "Attendance and homework",
            TutorAcademicRecord,
            "booking__slot__tutor",
            "updated_at",
            ("attendance", "homework", "booking__reference", "homework_backup_at"),
            lambda r: (
                f"{r.get_attendance_display() or 'Attendance not recorded'} / "
                f"{r.get_homework_display() or 'Homework not recorded'}",
                r.booking.reference,
            ),
        ),
        (
            "library",
            "Library uploads",
            LibraryResource,
            "uploaded_by",
            "updated_at",
            ("title", "is_published"),
            lambda r: ("Published" if r.is_published else "Unpublished", r.title),
        ),
        (
            "assignments",
            "Course assignments",
            TutorCourseAssignment,
            "tutor",
            "updated_at",
            ("course__title", "is_active"),
            lambda r: ("Active assignment" if r.is_active else "Inactive assignment", r.course.title),
        ),
        (
            "personnel",
            "Contracts, leave and resignations",
            TutorPersonnelRecord,
            "tutor",
            "created_at",
            ("kind", "status"),
            lambda r: (r.get_status_display(), r.get_kind_display()),
        ),
        (
            "earnings",
            "Earnings",
            TutorEarning,
            "tutor",
            "updated_at",
            ("service", "state"),
            lambda r: (r.get_state_display(), r.get_service_display()),
        ),
        (
            "payouts",
            "Payouts and receipts",
            TutorPayout,
            "earning__tutor",
            "updated_at",
            ("state", "receipt_emailed_at"),
            lambda r: (r.get_state_display(), "Receipt sent" if r.receipt_emailed_at else "No receipt sent recorded"),
        ),
    )
    sections = []
    for slug, title, model, tutor, date_field, fields, describe in sources:
        selected = (date_field, *fields, f"{tutor}__first_name", f"{tutor}__last_name", f"{tutor}__username")
        joins = {field.rsplit("__", 1)[0] for field in selected if "__" in field}
        recent = (
            model.objects.filter(**{f"{tutor}__in": tutor_ids})
            .select_related(*sorted(joins))
            .only(*selected)
            .order_by(f"-{date_field}", "-pk")[:limit]
        )
        rows = []
        for record in recent:
            teacher: Any = record
            for part in tutor.split("__"):
                teacher = getattr(teacher, part)
            state, label = describe(record)
            rows.append(
                {
                    "tutor": teacher.get_full_name() or teacher.get_username(),
                    "state": state,
                    "steps": tutor_steps(slug, record, now),
                    "label": label,
                    "at": getattr(record, date_field),
                    "url": reverse(f"admin:content_{model._meta.model_name}_change", args=[record.pk]),
                }
            )
        sections.append(
            {
                "title": title,
                "slug": slug,
                "rows": rows,
                "url": reverse(f"admin:content_{model._meta.model_name}_changelist"),
            }
        )
    return sections


def render_tutor_workflows(site, request):
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])
    now = timezone.now()
    enabled = tutor_presence_enabled()
    roster = _roster(now, enabled)
    total, status_bars = _status_data(roster)
    roster = roster.annotate(has_video_upload=Exists(VideoAsset.objects.filter(submitted_by_id=OuterRef("pk"))))
    status_filter = request.GET.get("status")
    if status_filter == "present":
        roster = roster.filter(host_present=True)
    elif status_filter == "scheduled":
        roster = roster.filter(has_booking=True, host_present=False)
    elif status_filter == "idle":
        roster = roster.filter(has_booking=False)
    elif status_filter == "uploaded":
        roster = roster.filter(has_video_upload=True)
    else:
        status_filter = ""
    paginator = Paginator(
        roster.only("first_name", "last_name", "username").order_by("first_name", "last_name", "pk"), 24
    )
    page = paginator.get_page(request.GET.get("page", "1"))
    for member in page:
        member.workflow_steps = tutor_live_steps(member, enabled)
    daily = _weekly_uploads(now)
    query = {"status": status_filter, "page": page.number}
    fragment = request.GET.get("fragment") == "1"
    request.current_app = site.name
    response = TemplateResponse(
        request,
        "admin/amaris_tutor_workflow_fragment.html" if fragment else "admin/amaris_tutor_workflows.html",
        {
            **({} if fragment else site.each_context(request)),
            "title": "Tutor Workflows",
            "last_checked": timezone.localtime(now),
            "total_tutors": total,
            "status_bars": status_bars,
            "status_max": max(total, 1),
            "presence_enabled": enabled,
            "daily_uploads": daily,
            "uploads_total": sum(n for d, n in daily),
            "uploads_max": max(1, *(n for d, n in daily)),
            "sections": add_stage_totals(_recent_streams(now)),
            "status_filter": status_filter,
            "page_obj": page,
            "poll_url": "?" + urlencode({**query, "fragment": "1"}),
            "refresh_url": "?" + urlencode(query),
        },
    )
    if fragment:
        response["X-Amaris-Workflow-Fragment"] = "1"
    return response
