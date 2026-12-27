"""Verified Supabase tutors manage only their own live-class availability.

Tutor membership is approved in Django's Tutors group. No student endpoint,
public session, Supabase role claim or browser-supplied tutor ID grants access.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, F, Prefetch, When
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import SupabaseStudentAuthentication
from .class_recording_views import (
    ClassRecordingSerializer,
    TutorRecordingMixin,
    TutorRecordingUploadMixin,
    recording_rows,
)
from .models import LIVE_CLASS_MAX_HOURS, LiveClassBooking, TutorApplication, TutorAvailabilitySlot, TutorRecord
from .services.live_class_recordings import can_upload, watchable_recordings
from .services.live_classes import LIVE_CLASS_PRICE, price_for_live_class_slot
from .services.zoom_links import can_change_zoom_link, zoom_link_problem
from .teaching import teacher_note

TUTOR_GROUP = "Tutors"
RESERVED_STATUSES = (
    LiveClassBooking.Status.REQUESTED,
    LiveClassBooking.Status.PENDING_PAYMENT,
    LiveClassBooking.Status.CONFIRMED,
    LiveClassBooking.Status.PAYMENT_REVIEW,
    LiveClassBooking.Status.COMPLETED,
)


class SupabaseTutorAuthentication(BaseAuthentication):
    """Reuse authoritative Supabase Auth validation without creating student profiles."""

    def authenticate(self, request):
        header = get_authorization_header(request).split()
        if not header:
            return None
        if len(header) != 2 or header[0].lower() != b"bearer":
            raise AuthenticationFailed("A verified Supabase session is required.")
        try:
            token = header[1].decode("ascii")
        except UnicodeDecodeError as exc:
            raise AuthenticationFailed("Invalid tutor session.") from exc

        # Deliberately do not support synthetic acceptance identities for tutors.
        payload = SupabaseStudentAuthentication()._validate_token(token)
        email = str(payload.get("email") or "").strip().lower()
        if not payload.get("id") or not email or not payload.get("email_confirmed_at"):
            raise AuthenticationFailed("A verified email address is required.")

        users = list(
            get_user_model()
            .objects.filter(email__iexact=email, is_active=True, groups__name=TUTOR_GROUP)
            .distinct()[:2]
        )
        if len(users) != 1:
            raise AuthenticationFailed("Tutor access has not been approved for this account.")
        try:
            subject_id = UUID(str(payload["id"]))
        except (TypeError, ValueError):
            subject_id = None
        return users[0], {"provider": "supabase", "role": "tutor", "subject_id": subject_id}

    def authenticate_header(self, request):
        return "Bearer"


class TutorOnlyAPIView(APIView):
    authentication_classes = (SupabaseTutorAuthentication,)
    permission_classes = (IsAuthenticated,)


class TutorSlotWriteSerializer(serializers.Serializer):
    programme = serializers.ChoiceField(choices=TutorAvailabilitySlot.Programme.choices)
    subject = serializers.ChoiceField(choices=TutorAvailabilitySlot.Subject.choices)
    level = serializers.CharField(max_length=80, trim_whitespace=True, min_length=2)
    starts_at = serializers.DateTimeField()
    duration_hours = serializers.IntegerField(min_value=1, max_value=LIVE_CLASS_MAX_HOURS)
    zoom_join_url = serializers.URLField(max_length=200)
    is_active = serializers.BooleanField(default=True)

    def validate_zoom_join_url(self, value):
        # A slot saved before links were checked can still be paused.
        if value != self.context.get("saved_zoom_link") and (problem := zoom_link_problem(value)):
            raise serializers.ValidationError(problem)
        return value

    def validate_starts_at(self, value):
        if value <= timezone.now():
            raise serializers.ValidationError("Choose a future start time.")
        return value


class TutorSlotResponseSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    programme = serializers.CharField()
    subject = serializers.CharField()
    level = serializers.CharField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    duration_hours = serializers.IntegerField()
    zoom_join_url = serializers.URLField()
    is_active = serializers.BooleanField()
    price = serializers.CharField()
    reserved = serializers.BooleanField()
    editable = serializers.BooleanField()


class TutorAcademicWriteSerializer(serializers.Serializer):
    attendance = serializers.ChoiceField(choices=("", "attended", "missed", "excused"), allow_blank=True)
    homework = serializers.ChoiceField(choices=("", "assigned", "submitted"), allow_blank=True)
    score = serializers.IntegerField(min_value=0, max_value=100, allow_null=True)


class TutorAcademicBookingView(TutorOnlyAPIView):
    @extend_schema(request=TutorAcademicWriteSerializer, responses={200: TutorAcademicWriteSerializer})
    def patch(self, request, reference):
        from content.services.tutor_academic_activity import eligible_bookings
        from content.tutor_academic_models import TutorAcademicRecord

        serializer = TutorAcademicWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            booking = (
                eligible_bookings(request.user, timezone.now()).select_for_update().filter(reference=reference).first()
            )
            if booking is None:
                return Response({"detail": "Eligible tutor booking not found."}, status=status.HTTP_404_NOT_FOUND)
            record, _ = TutorAcademicRecord.objects.get_or_create(
                booking=booking, defaults={"recorded_by": request.user}
            )
            for key, value in serializer.validated_data.items():
                if key == "homework" and record.homework_file:
                    continue
                if key == "attendance" and not value and record.zoom_joined_at:
                    value = "attended"
                setattr(record, key, value)
            record.recorded_by = request.user
            record.save(update_fields=["attendance", "homework", "score", "recorded_by", "updated_at"])
        response = Response(TutorAcademicWriteSerializer(record).data)
        response["Cache-Control"] = "private, no-store"
        response["Vary"] = "Authorization"
        return response


class TutorBookingResponseSerializer(serializers.Serializer):
    reference = serializers.CharField()
    status = serializers.CharField()
    topic = serializers.CharField()
    programme = serializers.CharField()
    subject = serializers.CharField()
    level = serializers.CharField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    duration_hours = serializers.IntegerField()
    amount = serializers.CharField()
    student_name = serializers.CharField(allow_blank=True)
    student_email = serializers.EmailField(allow_blank=True)
    zoom_join_url = serializers.URLField(allow_blank=True)
    zoom_link_editable = serializers.BooleanField()
    academic_editable = serializers.BooleanField()
    academic_record = TutorAcademicWriteSerializer(allow_null=True)
    homework_uploaded = serializers.BooleanField()
    zoom_joined_at = serializers.DateTimeField(allow_null=True)
    answer_due = serializers.DateTimeField(allow_null=True)
    student_first_name = serializers.CharField(allow_blank=True)
    school_teacher = serializers.BooleanField()
    teacher_note = serializers.CharField(allow_blank=True)
    decline_reason = serializers.CharField(allow_blank=True)
    recordings = ClassRecordingSerializer(many=True)
    recording_upload = serializers.BooleanField()


def tutor_contact_cell(request):
    """Only reuse the signed-in tutor's own previously supplied contact number."""
    subject_id = (request.auth or {}).get("subject_id")
    if not subject_id:
        return ""
    return (
        TutorApplication.objects.filter(supabase_user_id=subject_id, email__iexact=request.user.email)
        .values_list("phone", flat=True)
        .first()
        or ""
    )


class TutorIdentitySerializer(serializers.Serializer):
    name = serializers.CharField()
    email = serializers.EmailField()
    cell = serializers.CharField(allow_blank=True)
    number = serializers.CharField(allow_null=True)


class TutorSummarySerializer(serializers.Serializer):
    upcoming_slots = serializers.IntegerField()
    confirmed_classes = serializers.IntegerField()


class TutorHistoryTotalsSerializer(serializers.Serializer):
    slots = serializers.IntegerField()
    bookings = serializers.IntegerField()
    completed_bookings = serializers.IntegerField()
    students = serializers.IntegerField()
    completed_sessions = serializers.IntegerField()
    scheduled_teaching_hours = serializers.FloatField()
    earnings = serializers.CharField()


class TutorHistoryMonthSerializer(serializers.Serializer):
    month = serializers.CharField()
    slots = serializers.IntegerField()
    bookings = serializers.IntegerField()
    completed_bookings = serializers.IntegerField()
    completed_sessions = serializers.IntegerField()
    scheduled_teaching_hours = serializers.FloatField()
    earnings = serializers.CharField()


class TutorHistorySerializer(serializers.Serializer):
    currency = serializers.CharField()
    timezone = serializers.CharField()
    totals = TutorHistoryTotalsSerializer()
    monthly = TutorHistoryMonthSerializer(many=True)


class TutorActivityWeekSerializer(serializers.Serializer):
    week = serializers.DateField()
    sessions = serializers.IntegerField()
    hours = serializers.FloatField()


class TutorActivityTopicSerializer(serializers.Serializer):
    topic = serializers.CharField()
    sessions = serializers.IntegerField()
    hours = serializers.FloatField()


class TutorActivityStudentSerializer(serializers.Serializer):
    student = serializers.CharField()
    course = serializers.CharField()
    sessions = serializers.IntegerField()


class TutorActivitySerializer(serializers.Serializer):
    start = serializers.DateField()
    as_of = serializers.DateField()
    sessions = serializers.IntegerField()
    active_students = serializers.IntegerField()
    hours = serializers.FloatField()
    weekly = TutorActivityWeekSerializer(many=True)
    topics = TutorActivityTopicSerializer(many=True)
    students = TutorActivityStudentSerializer(many=True)
    student_rows = serializers.IntegerField()


class TutorAcademicMetricsSerializer(serializers.Serializer):
    average_score = serializers.FloatField(allow_null=True)
    assessed = serializers.IntegerField()
    attended = serializers.IntegerField()
    missed = serializers.IntegerField()
    excused = serializers.IntegerField()
    attendance_rate = serializers.FloatField(allow_null=True)
    homework_assigned = serializers.IntegerField()
    homework_submitted = serializers.IntegerField()
    homework_completion = serializers.FloatField(allow_null=True)


class TutorAcademicTotalsSerializer(TutorAcademicMetricsSerializer):
    eligible_bookings = serializers.IntegerField()
    score_change = serializers.FloatField(allow_null=True)


class TutorAcademicWeekSerializer(TutorAcademicMetricsSerializer):
    week = serializers.DateField()


class TutorAcademicTopicSerializer(serializers.Serializer):
    topic = serializers.CharField()
    average_score = serializers.FloatField(allow_null=True)
    assessed = serializers.IntegerField()


class TutorAcademicDaySerializer(serializers.Serializer):
    day = serializers.IntegerField()
    missed = serializers.IntegerField()


class TutorAcademicProgressWeekSerializer(serializers.Serializer):
    week = serializers.DateField()
    average_score = serializers.FloatField(allow_null=True)


class TutorAcademicProgressSerializer(serializers.Serializer):
    student = serializers.CharField()
    weekly = TutorAcademicProgressWeekSerializer(many=True)


class TutorAcademicStudentSerializer(TutorActivityStudentSerializer):
    average_score = serializers.FloatField(allow_null=True)
    change = serializers.FloatField(allow_null=True)


class TutorAcademicActivitySerializer(serializers.Serializer):
    totals = TutorAcademicTotalsSerializer()
    weekly = TutorAcademicWeekSerializer(many=True)
    topics = TutorAcademicTopicSerializer(many=True)
    missed_weekdays = TutorAcademicDaySerializer(many=True)
    individual_progress = TutorAcademicProgressSerializer(many=True)
    students = TutorAcademicStudentSerializer(many=True)
    student_rows = serializers.IntegerField()


class TutorDashboardResponseSerializer(serializers.Serializer):
    tutor = TutorIdentitySerializer()
    rate_per_hour = serializers.CharField()
    max_hours = serializers.IntegerField()
    recording_enabled = serializers.BooleanField()
    slots = TutorSlotResponseSerializer(many=True)
    bookings = TutorBookingResponseSerializer(many=True)
    summary = TutorSummarySerializer()
    analytics = TutorHistorySerializer()
    teaching_activity = TutorActivitySerializer()
    academic_activity = TutorAcademicActivitySerializer()


class TutorEarningsCategorySerializer(serializers.Serializer):
    count = serializers.IntegerField()
    students = serializers.IntegerField()
    gross = serializers.DecimalField(max_digits=12, decimal_places=2)
    earned = serializers.DecimalField(max_digits=12, decimal_places=2)


class TutorConfirmedPaymentSerializer(serializers.Serializer):
    reference = serializers.CharField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    service = serializers.CharField()
    settled_at = serializers.DateTimeField()


class TutorPaymentHistorySerializer(serializers.Serializer):
    payments = TutorConfirmedPaymentSerializer(many=True)
    page = serializers.IntegerField()
    total_pages = serializers.IntegerField()


class TutorEarningsResponseSerializer(serializers.Serializer):
    currency = serializers.CharField()
    categories = serializers.DictField(child=TutorEarningsCategorySerializer())
    unique_students = serializers.IntegerField()
    total = serializers.DecimalField(max_digits=12, decimal_places=2)
    paid_out = serializers.DecimalField(max_digits=12, decimal_places=2)
    outstanding = serializers.DecimalField(max_digits=12, decimal_places=2)
    classes_attended = serializers.IntegerField()
    bank_account_mask = serializers.CharField()
    recipient_verified = serializers.BooleanField()
    payment_history = TutorPaymentHistorySerializer()


class TutorEarningsView(TutorOnlyAPIView):
    """Amounts and aggregate paid-student counts, never student identities or bank numbers."""

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Vary"] = "Authorization"
        return response

    @extend_schema(responses={200: TutorEarningsResponseSerializer})
    def get(self, request):
        from content.services.tutor_finance import confirmed_tutor_payments, tutor_dashboard_stats
        from content.tutor_finance_models import TutorPaymentProfile

        stats = tutor_dashboard_stats(request.user)
        profile = TutorPaymentProfile.objects.filter(tutor=request.user).first()
        return Response(
            {
                "currency": "ZAR",
                "categories": stats["categories"],
                "unique_students": stats["unique_students"],
                "total": stats["total"],
                "paid_out": stats["paid_out"],
                "outstanding": stats["outstanding"],
                "classes_attended": stats["classes_attended"],
                "bank_account_mask": (
                    ("****" + profile.account_last_four) if profile and profile.account_last_four else ""
                ),
                "recipient_verified": bool(profile and profile.is_active and profile.recipient_verified_at),
                "payment_history": confirmed_tutor_payments(request.user, request.query_params.get("payments_page")),
            }
        )


class TutorMonthlyReportSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    month = serializers.DateField()
    reference = serializers.CharField()
    earned = serializers.CharField(source="figures.earned")
    paid = serializers.CharField(source="figures.paid")
    closing = serializers.CharField(source="figures.closing")
    emailed_at = serializers.DateTimeField(allow_null=True)


class PrivateTutorReportView(TutorOnlyAPIView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Vary"] = "Authorization"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class TutorMonthlyReportListView(PrivateTutorReportView):
    """The signed-in tutor's own reports for the latest three years."""

    @extend_schema(responses={200: TutorMonthlyReportSerializer(many=True)})
    def get(self, request):
        return Response(TutorMonthlyReportSerializer(request.user.monthly_reports.all()[:36], many=True).data)


class TutorMonthlyReportDownloadView(PrivateTutorReportView):
    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, report_id):
        from content.services.tutor_monthly_reports import report_filename, report_pdf

        report = get_object_or_404(request.user.monthly_reports.select_related("tutor"), pk=report_id)
        response = HttpResponse(report_pdf(report), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{report_filename(report)}"'
        return response


def _slot_data(slot):
    reserved = slot.bookings.filter(status__in=RESERVED_STATUSES).exists()
    return {
        "id": slot.pk,
        "programme": slot.programme,
        "subject": slot.subject,
        "level": slot.level,
        "starts_at": slot.starts_at,
        "ends_at": slot.ends_at,
        "duration_hours": slot.duration_hours,
        "zoom_join_url": slot.zoom_join_url,
        "is_active": slot.is_active,
        "price": f"{price_for_live_class_slot(slot):.2f}",
        "reserved": reserved,
        "editable": slot.starts_at > timezone.now() and not reserved,
    }


def _save_tutor_slot(tutor, attrs, *, slot=None):
    """Serialize edits by tutor; model overlap checks remain authoritative."""
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=tutor.pk)
        if slot is None:
            slot = TutorAvailabilitySlot(tutor=tutor)
        else:
            slot = TutorAvailabilitySlot.objects.select_for_update().get(pk=slot.pk, tutor_id=tutor.pk)
            if slot.bookings.filter(status__in=RESERVED_STATUSES).exists():
                raise serializers.ValidationError(
                    {"detail": "A reserved or paid session cannot be changed. Contact the academy."}
                )
            if slot.starts_at <= timezone.now():
                raise serializers.ValidationError({"detail": "Past sessions cannot be edited."})

        for key in (
            "programme",
            "subject",
            "level",
            "starts_at",
            "zoom_join_url",
            "is_active",
        ):
            if key in attrs:
                setattr(slot, key, attrs[key])

        hours = attrs.get("duration_hours", slot.duration_hours if slot.pk else None)
        if hours is None or not 1 <= hours <= LIVE_CLASS_MAX_HOURS:
            raise serializers.ValidationError({"duration_hours": "Choose a valid number of hours."})
        slot.ends_at = slot.starts_at + timedelta(hours=hours)

        try:
            slot.full_clean()
            slot.save()
        except (DjangoValidationError, IntegrityError) as exc:
            if isinstance(exc, DjangoValidationError):
                raise serializers.ValidationError({"detail": "; ".join(exc.messages)}) from exc
            raise serializers.ValidationError({"detail": "This tutor time is no longer available."}) from exc
        return slot


class TutorDashboardView(TutorOnlyAPIView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        patch_vary_headers(response, ("Authorization",))
        return response

    @extend_schema(responses={200: TutorDashboardResponseSerializer})
    def get(self, request):
        from content.services.tutor_academic_activity import tutor_academic_activity
        from content.services.tutor_history import tutor_history
        from content.services.tutor_teaching_activity import tutor_teaching_activity

        now = timezone.now()
        slots = (
            TutorAvailabilitySlot.objects.filter(tutor=request.user, requested=False)
            .prefetch_related("bookings")
            .order_by("-starts_at")[:120]
        )
        bookings = (
            LiveClassBooking.objects.filter(slot__tutor=request.user)
            .select_related("slot", "student", "academic_record")
            .prefetch_related(Prefetch("recordings", watchable_recordings(), to_attr="watchable"))
            # Requests that still need an answer always come first, soonest class at the top.
            .annotate(
                waiting=Case(
                    When(
                        status=LiveClassBooking.Status.REQUESTED,
                        hold_expires_at__gt=now,
                        then=F("slot__starts_at"),
                    )
                )
            )
            .order_by(F("waiting").asc(nulls_last=True), "-slot__starts_at")[:120]
        )
        items = []
        for booking in bookings:
            # Unverified payments never disclose student contact details or Zoom links.
            paid = bool(
                booking.gateway_verified_at
                and booking.status
                in (
                    LiveClassBooking.Status.CONFIRMED,
                    LiveClassBooking.Status.COMPLETED,
                )
            )
            waiting = booking.status == LiveClassBooking.Status.REQUESTED and booking.hold_expires_at > now
            academic_editable = bool(paid and booking.slot.ends_at <= now)
            academic_record = getattr(booking, "academic_record", None) if academic_editable else None
            items.append(
                {
                    "reference": booking.reference,
                    "status": booking.status,
                    "topic": booking.topic,
                    "programme": booking.programme,
                    "subject": booking.subject,
                    "level": booking.level,
                    "starts_at": booking.slot.starts_at,
                    "ends_at": booking.slot.ends_at,
                    "duration_hours": booking.slot.duration_hours,
                    "amount": f"{booking.amount:.2f}",
                    "student_name": (
                        f"{booking.student.first_name} {booking.student.last_name}".strip() if paid else ""
                    ),
                    "student_email": booking.student.email if paid else "",
                    "zoom_join_url": booking.slot.zoom_join_url if paid else "",
                    "zoom_link_editable": can_change_zoom_link(booking),
                    "academic_editable": academic_editable,
                    "academic_record": TutorAcademicWriteSerializer(academic_record).data if academic_record else None,
                    "homework_uploaded": bool(academic_record and academic_record.homework_file),
                    "zoom_joined_at": academic_record.zoom_joined_at if academic_record else None,
                    "answer_due": booking.hold_expires_at if waiting else None,
                    "student_first_name": booking.student.first_name if waiting else "",
                    "school_teacher": booking.student.is_teacher and (waiting or paid),
                    "teacher_note": teacher_note(booking.student) if waiting or paid else "",
                    "decline_reason": booking.decline_reason,
                    "recordings": recording_rows(booking.watchable) if paid else [],
                    "recording_upload": can_upload(booking, now),
                }
            )
        return Response(
            {
                "tutor": {
                    "name": request.user.get_full_name().strip() or request.user.username,
                    "email": request.user.email,
                    "cell": tutor_contact_cell(request),
                    "number": TutorRecord.objects.filter(tutor=request.user)
                    .values_list("tutor_number", flat=True)
                    .first(),
                },
                "rate_per_hour": f"{LIVE_CLASS_PRICE:.2f}",
                "max_hours": LIVE_CLASS_MAX_HOURS,
                "recording_enabled": settings.LIVE_CLASS_RECORDING_ENABLED,
                "slots": [_slot_data(s) for s in slots],
                "bookings": items,
                "analytics": tutor_history(request.user, now=now),
                "teaching_activity": tutor_teaching_activity(request.user, now=now),
                "academic_activity": tutor_academic_activity(request.user, now),
                "summary": {
                    "upcoming_slots": TutorAvailabilitySlot.objects.filter(
                        tutor=request.user, starts_at__gt=now, is_active=True, requested=False
                    ).count(),
                    "confirmed_classes": LiveClassBooking.objects.filter(
                        slot__tutor=request.user,
                        status=LiveClassBooking.Status.CONFIRMED,
                    ).count(),
                },
            }
        )


class TutorRecordingUploadView(TutorRecordingUploadMixin, TutorOnlyAPIView):
    """Start uploading the video of the tutor's own class."""


class TutorClassRecordingView(TutorRecordingMixin, TutorOnlyAPIView):
    """Watch, confirm or take back one video of the tutor's own class."""


class TutorSlotCreateView(TutorOnlyAPIView):
    @extend_schema(request=TutorSlotWriteSerializer, responses={201: TutorSlotResponseSerializer})
    def post(self, request):
        serializer = TutorSlotWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        slot = _save_tutor_slot(request.user, serializer.validated_data)
        return Response(_slot_data(slot), status=status.HTTP_201_CREATED)


class TutorSlotUpdateView(TutorOnlyAPIView):
    @extend_schema(request=TutorSlotWriteSerializer, responses={200: TutorSlotResponseSerializer})
    def patch(self, request, slot_id: int):
        with transaction.atomic():
            try:
                owned_slot = TutorAvailabilitySlot.objects.get(pk=slot_id, tutor=request.user, requested=False)
            except TutorAvailabilitySlot.DoesNotExist:
                return Response(
                    {"detail": "Tutor session not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            data = {
                "programme": owned_slot.programme,
                "subject": owned_slot.subject,
                "level": owned_slot.level,
                "starts_at": owned_slot.starts_at,
                "duration_hours": owned_slot.duration_hours,
                "zoom_join_url": owned_slot.zoom_join_url,
                "is_active": owned_slot.is_active,
            }
            data.update(request.data)
            pausing = request.data.get("is_active") is False and "zoom_join_url" not in request.data
            serializer = TutorSlotWriteSerializer(
                data=data, context={"saved_zoom_link": owned_slot.zoom_join_url} if pausing else {}
            )
            serializer.is_valid(raise_exception=True)
            slot = _save_tutor_slot(request.user, serializer.validated_data, slot=owned_slot)
        return Response(_slot_data(slot))
