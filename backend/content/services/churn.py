"""Explainable retention signals based on recorded Amaris operations."""

from datetime import UTC, timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from content.churn_models import ChurnAssessment, ChurnSnapshot
from content.library_models import LibraryResource
from content.models import (
    Enrollment,
    LiveClassBooking,
    Payment,
    StudentRecord,
    TutorAvailabilitySlot,
    VideoAsset,
    VideoRequest,
)
from content.services.course_entitlement import verified_course_purchase
from content.services.video_requests import ACTIVE_QUEUE_STATUSES
from content.tutor_academic_models import TutorAcademicRecord
from content.tutor_finance_models import TutorEarning, TutorPayout
from content.tutor_personnel_models import TutorPersonnelRecord
from content.tutor_views import TUTOR_GROUP

REFRESH_HOURS = 6
STUDENT_SIGNALS = {
    "inactive": (35, "No recent learning or purchase activity", "No recorded activity in 45 days"),
    "checkout": (25, "Unresolved course checkout", "A failed, cancelled or stalled checkout in the last 14 days"),
    "missed": (45, "Repeated missed lessons", "Two or more explicit absences in the last 30 days"),
    "video": (35, "Paid video still waiting", "Verified request has been open for at least seven days"),
    "payment_review": (45, "Payment needing attention", "A recent verified refund or paid service under review"),
}
TUTOR_SIGNALS = {
    "inactive": (
        35,
        "No recent teaching or content contributions",
        "Previously active, with no activity in 30 days or confirmed booking ahead",
    ),
    "availability": (
        25,
        "No scheduled work or available slots",
        "Previously active, with no activity planned in 14 days",
    ),
    "payout": (45, "Payout needs attention", "Eligible for 14 days without payout, or a payout failed"),
    "video": (25, "Assigned paid video still waiting", "Open assigned request is at least seven days old"),
    "resignation": (75, "Resignation notice recorded", "A submitted or acknowledged notice is on record"),
}


def _student_accounts(now):
    paid_courses = Payment.objects.filter(student_id=OuterRef("pk"), amount__gt=0, gateway_verified_at__lte=now)
    paid_bookings = LiveClassBooking.objects.filter(
        student_id=OuterRef("pk"), amount__gt=0, paid_at__lte=now, gateway_verified_at__lte=now
    )
    paid_videos = VideoRequest.objects.filter(
        student_id=OuterRef("pk"), amount__gt=0, paid_at__lte=now, gateway_verified_at__lte=now
    )
    valid_courses = paid_courses.filter(status=Payment.Status.PAID)
    valid_bookings = paid_bookings.filter(
        status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED)
    )
    learning = Enrollment.objects.filter(
        student_id=OuterRef("pk"),
        status__in=(Enrollment.Status.ACTIVE, Enrollment.Status.COMPLETED),
        progress_updated_at__range=(now - timedelta(days=45), now),
    ).filter(verified_course_purchase())
    missed = TutorAcademicRecord.objects.filter(
        booking__student_id=OuterRef("pk"),
        booking__gateway_verified_at__lte=now,
        booking__paid_at__lte=now,
        booking__amount__gt=0,
        booking__status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED),
        booking__slot__ends_at__range=(now - timedelta(days=30), now),
        attendance=TutorAcademicRecord.Attendance.MISSED,
        zoom_joined_at__isnull=True,
    )
    # Look for a later verified payment for each affected course, not just any
    # purchase by that student.
    settled_retry = Payment.objects.filter(
        student_id=OuterRef("student_id"),
        course_id=OuterRef("course_id"),
        status=Payment.Status.PAID,
        amount__gt=0,
        gateway_verified_at__lte=now,
        paid_at__gte=OuterRef("created_at"),
    )
    checkout = (
        Payment.objects.filter(
            student_id=OuterRef("pk"), created_at__range=(now - timedelta(days=14), now), amount__gt=0
        )
        .filter(
            Q(status__in=(Payment.Status.FAILED, Payment.Status.CANCELLED))
            | Q(
                status=Payment.Status.PENDING, gateway_verified_at__isnull=True, created_at__lte=now - timedelta(days=1)
            )
        )
        .filter(~Exists(settled_retry))
    )
    return (
        StudentRecord.objects.filter(is_active=True, created_at__lte=now)
        .filter(
            Exists(paid_courses.filter(status__in=(Payment.Status.PAID, Payment.Status.REFUNDED)))
            | Exists(paid_bookings)
            | Exists(paid_videos)
        )
        .annotate(
            inactive=(
                ~Exists(valid_courses.filter(paid_at__gte=now - timedelta(days=45)))
                & ~Exists(valid_bookings.filter(slot__ends_at__gte=now - timedelta(days=45)))
                & ~Exists(learning)
                & ~Exists(
                    paid_videos.filter(
                        Q(paid_at__gte=now - timedelta(days=45)) | Q(video_ready_at__gte=now - timedelta(days=45))
                    )
                )
                & Q(created_at__lte=now - timedelta(days=45))
            ),
            checkout=Exists(checkout),
            missed=Exists(missed[1:]),
            video=Exists(
                paid_videos.filter(
                    paid_at__lte=now - timedelta(days=7),
                    status__in=ACTIVE_QUEUE_STATUSES,
                )
            ),
            payment_review=(
                Exists(paid_courses.filter(status=Payment.Status.REFUNDED, updated_at__gte=now - timedelta(days=30)))
                | Exists(paid_bookings.filter(status=LiveClassBooking.Status.PAYMENT_REVIEW))
                | Exists(paid_videos.filter(status=VideoRequest.Status.PAYMENT_REVIEW))
            ),
        )
    )


def _tutor_accounts(now):
    today = timezone.localdate(now)
    lookback = now - timedelta(days=30)
    bookings = LiveClassBooking.objects.filter(
        slot__tutor_id=OuterRef("pk"), amount__gt=0, paid_at__lte=now, gateway_verified_at__lte=now
    )
    delivered = bookings.filter(status=LiveClassBooking.Status.COMPLETED, slot__ends_at__lte=now)
    booked = bookings.filter(status=LiveClassBooking.Status.CONFIRMED, slot__ends_at__gt=now)
    uploads = VideoAsset.objects.filter(submitted_by_id=OuterRef("pk"), created_at__lte=now)
    library = LibraryResource.objects.filter(uploaded_by_id=OuterRef("pk"), created_at__lte=now)
    videos = VideoRequest.objects.filter(
        assigned_tutor_id=OuterRef("pk"), amount__gt=0, paid_at__lte=now, gateway_verified_at__lte=now
    )
    leave = TutorPersonnelRecord.objects.filter(
        tutor_id=OuterRef("pk"),
        kind=TutorPersonnelRecord.Kind.LEAVE,
        status=TutorPersonnelRecord.Status.APPROVED,
        start_date__lte=today + timedelta(days=14),
        end_date__gte=today,
    )
    availability = TutorAvailabilitySlot.objects.filter(
        tutor_id=OuterRef("pk"),
        is_active=True,
        starts_at__range=(now, now + timedelta(days=14)),
    )
    experienced = (
        Exists(delivered)
        | Exists(uploads)
        | Exists(library)
        | Exists(videos.filter(status=VideoRequest.Status.READY, video_ready_at__lte=now))
    )
    active = (
        Exists(delivered.filter(slot__ends_at__gte=lookback))
        | Exists(booked)
        | Exists(uploads.filter(created_at__gte=lookback))
        | Exists(library.filter(created_at__gte=lookback))
        | Exists(videos.filter(status=VideoRequest.Status.READY, video_ready_at__range=(lookback, now)))
    )
    # READY earnings are eligible, unlike settlements still intentionally held.
    eligible = TutorEarning.objects.filter(tutor_id=OuterRef("pk"), state=TutorEarning.State.READY)
    return (
        get_user_model()
        .objects.filter(groups__name=TUTOR_GROUP, is_active=True, date_joined__lte=now)
        .annotate(
            inactive=experienced & ~Exists(leave) & ~active,
            availability=(
                experienced
                & ~Exists(leave)
                & ~Exists(booked.filter(slot__starts_at__lte=now + timedelta(days=14)))
                & ~Exists(availability)
            ),
            payout=Exists(
                eligible.exclude(payout__state=TutorPayout.State.PAID).filter(
                    Q(eligible_at__lte=now - timedelta(days=14)) | Q(payout__state=TutorPayout.State.FAILED)
                )
            ),
            video=Exists(
                videos.filter(
                    paid_at__lte=now - timedelta(days=7),
                    status__in=ACTIVE_QUEUE_STATUSES,
                )
            ),
            resignation=Exists(
                TutorPersonnelRecord.objects.filter(
                    tutor_id=OuterRef("pk"),
                    kind=TutorPersonnelRecord.Kind.RESIGNATION,
                    status__in=(TutorPersonnelRecord.Status.SUBMITTED, TutorPersonnelRecord.Status.APPROVED),
                    created_at__lte=now,
                )
            ),
        )
    )


def _score_snapshot(snapshot, cohort, accounts, signals):
    bands = dict.fromkeys(ChurnAssessment.Band.values, 0)
    totals = dict.fromkeys(signals, 0)
    batch = []
    for pk, *flags in accounts.order_by("pk").values_list("pk", *signals).iterator(chunk_size=500):
        evidence = [key for key, flag in zip(signals, flags, strict=True) if flag]
        score = min(100, sum(signals[key][0] for key in evidence))
        band = ChurnAssessment.Band.WATCH if evidence else ChurnAssessment.Band.CLEAR
        if score >= 60:
            band = ChurnAssessment.Band.HIGH
        bands[band] += 1
        for key in evidence:
            totals[key] += 1
        batch.append(
            ChurnAssessment(snapshot=snapshot, band=band, score=score, signals=evidence, **{f"{cohort}_id": pk})
        )
        if len(batch) == 500:
            ChurnAssessment.objects.bulk_create(batch)
            batch.clear()
    ChurnAssessment.objects.bulk_create(batch)
    return {"total": sum(bands.values()), "bands": bands, "signals": totals}


@transaction.atomic
def refresh_churn_snapshot(now=None):
    now = (now or timezone.now()).astimezone(UTC)
    window = now.replace(hour=now.hour // REFRESH_HOURS * REFRESH_HOURS, minute=0, second=0, microsecond=0)
    snapshot, created = ChurnSnapshot.objects.get_or_create(window_start=window, defaults={"captured_at": now})
    if created:
        snapshot.summary = {
            "student": _score_snapshot(snapshot, "student", _student_accounts(now), STUDENT_SIGNALS),
            "tutor": _score_snapshot(snapshot, "tutor", _tutor_accounts(now), TUTOR_SIGNALS),
        }
        snapshot.save(update_fields=["summary"])
        # Older trends only need aggregate counts. Keep the previous day's
        # detail to avoid invalidating dashboard reads during publication.
        ChurnAssessment.objects.filter(snapshot__captured_at__lt=now - timedelta(days=1)).delete()
    return snapshot, created
