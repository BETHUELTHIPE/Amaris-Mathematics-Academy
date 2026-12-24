from __future__ import annotations

from django.conf import settings
from django.core.files.storage import storages
from django.db.models import Exists, OuterRef
from django.http import FileResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import SupabaseStudentAuthentication
from .class_recording_views import (
    ClassRecordingLinkSerializer,
    ClassRecordingSerializer,
    recording_link,
    recording_rows,
)
from .models import LiveClassBooking, TutorAvailabilitySlot, holding_booking_q
from .services import paystack
from .services.invoices import student_invoice_key
from .services.live_class_recordings import watchable_recordings
from .services.live_class_requests import request_unanswered
from .services.live_classes import create_live_class_checkout, payment_resumable_until, price_for_live_class_slot
from .services.payments import PaymentSecurityError
from .services.zoom_links import student_zoom_link


class LiveClassSlotFilterSerializer(serializers.Serializer):
    programme = serializers.ChoiceField(
        choices=TutorAvailabilitySlot.Programme.choices,
        required=False,
    )
    subject = serializers.ChoiceField(
        choices=TutorAvailabilitySlot.Subject.choices,
        required=False,
    )
    level = serializers.CharField(max_length=80, required=False, trim_whitespace=True)


class LiveClassSlotResponseSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    programme = serializers.CharField()
    programme_label = serializers.CharField()
    subject = serializers.CharField()
    subject_label = serializers.CharField()
    level = serializers.CharField()
    tutor = serializers.CharField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    duration_minutes = serializers.IntegerField()
    price = serializers.DecimalField(max_digits=10, decimal_places=2)
    currency = serializers.CharField()


class LiveClassSlotView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        parameters=[LiveClassSlotFilterSerializer],
        responses={200: LiveClassSlotResponseSerializer(many=True)},
    )
    def get(self, request):
        filters = LiveClassSlotFilterSerializer(data=request.query_params)
        filters.is_valid(raise_exception=True)
        values = filters.validated_data
        now = timezone.now()

        # Public availability is read-only. Expired holds are ignored by the
        # queryset below and cleaned up by the scheduled expiration task (or
        # by the locked checkout path). Never write booking state from GET.

        queryset = (
            TutorAvailabilitySlot.objects.filter(
                is_active=True,
                requested=False,
                starts_at__gt=now,
            )
            # Checkout cannot reserve a session without a provisioned Zoom link.
            .exclude(zoom_join_url="").select_related("tutor")
            # Also hides a slot when another booking of this tutor overlaps it.
            .exclude(
                Exists(
                    LiveClassBooking.objects.filter(
                        holding_booking_q(now),
                        slot__tutor_id=OuterRef("tutor_id"),
                        slot__starts_at__lt=OuterRef("ends_at"),
                        slot__ends_at__gt=OuterRef("starts_at"),
                    )
                )
            )
        )
        if values.get("programme"):
            queryset = queryset.filter(programme=values["programme"])
        if values.get("subject"):
            queryset = queryset.filter(subject=values["subject"])
        if values.get("level"):
            queryset = queryset.filter(level__iexact=values["level"])
        queryset = queryset.order_by("starts_at")[:100]

        payload = [
            {
                "id": slot.pk,
                "programme": slot.programme,
                "programme_label": slot.get_programme_display(),
                "subject": slot.subject,
                "subject_label": slot.get_subject_display(),
                "level": slot.level,
                "tutor": slot.tutor_display_name,
                "starts_at": slot.starts_at,
                "ends_at": slot.ends_at,
                "duration_minutes": max(
                    0,
                    int((slot.ends_at - slot.starts_at).total_seconds() // 60),
                ),
                "price": f"{price_for_live_class_slot(slot):.2f}",
                "currency": "ZAR",
            }
            for slot in queryset
            if slot.duration_hours
        ]
        return Response(payload)


class LiveClassCheckoutRequestSerializer(serializers.Serializer):
    slot_id = serializers.IntegerField(min_value=1)
    topic = serializers.CharField(min_length=2, max_length=180, trim_whitespace=True)
    idempotency_key = serializers.RegexField(r"^[A-Za-z0-9_-]{8,64}$")
    recording_agreed = serializers.BooleanField(default=False)
    payment_provider = serializers.ChoiceField(
        choices=LiveClassBooking.PaymentProvider.choices, default=LiveClassBooking.PaymentProvider.PAYFAST
    )


class LiveClassCheckoutResponseSerializer(serializers.Serializer):
    booking_reference = serializers.CharField()
    status = serializers.CharField()
    gateway_url = serializers.URLField()
    payment_provider = serializers.ChoiceField(choices=LiveClassBooking.PaymentProvider.choices)
    test_mode = serializers.BooleanField()
    fields = serializers.DictField(child=serializers.CharField())
    booking = serializers.DictField()


class LiveClassBookingStatusSerializer(serializers.Serializer):
    booking_reference = serializers.CharField()
    status = serializers.CharField()
    programme = serializers.CharField()
    subject = serializers.CharField()
    level = serializers.CharField()
    topic = serializers.CharField()
    tutor = serializers.CharField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    duration_minutes = serializers.IntegerField()
    currency = serializers.CharField()
    invoice_number = serializers.CharField(allow_blank=True, allow_null=True)
    invoice_ready = serializers.BooleanField()
    zoom_join_url = serializers.URLField(allow_blank=True)
    payment_resumable_until = serializers.DateTimeField(allow_null=True)
    programme_code = serializers.CharField()
    subject_code = serializers.CharField()
    tutor_accepted = serializers.BooleanField()
    tutor_answer_due = serializers.DateTimeField(allow_null=True)
    tutor_unanswered = serializers.BooleanField()
    decline_reason = serializers.CharField(allow_blank=True)
    will_be_recorded = serializers.BooleanField()
    recordings = ClassRecordingSerializer(many=True)


class LiveClassStudentAPIView(APIView):
    authentication_classes = (SupabaseStudentAuthentication,)
    permission_classes = (IsAuthenticated,)

    @property
    def student(self):
        return self.request.user.student

    def checkout_response(
        self, *, slot, topic: str, idempotency_key: str, payment_provider: str, recording_agreed: bool = False
    ) -> Response:
        try:
            checkout = create_live_class_checkout(
                student=self.student,
                slot=slot,
                topic=topic,
                idempotency_key=idempotency_key,
                payment_provider=payment_provider,
                recording_agreed=recording_agreed,
            )
        except paystack.PaystackUnavailable:
            return Response(
                {"detail": "Paystack is temporarily unavailable."}, status=status.HTTP_503_SERVICE_UNAVAILABLE
            )
        except PaymentSecurityError as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc

        booking = LiveClassBooking.objects.select_related("slot", "slot__tutor").get(
            reference=checkout.booking_reference
        )
        return Response(
            {
                "booking_reference": booking.reference,
                "status": booking.status,
                "gateway_url": checkout.gateway_url,
                "payment_provider": checkout.payment_provider,
                "test_mode": checkout.test_mode,
                "fields": checkout.fields,
                "booking": {
                    "programme": booking.get_programme_display(),
                    "subject": booking.get_subject_display(),
                    "level": booking.level,
                    "topic": booking.topic,
                    "tutor": booking.slot.tutor_display_name,
                    "starts_at": booking.slot.starts_at,
                    "ends_at": booking.slot.ends_at,
                    "duration_minutes": booking.slot.duration_hours * 60,
                    "amount": f"{booking.amount:.2f}",
                    "currency": booking.currency,
                },
            },
            status=status.HTTP_201_CREATED,
        )


class LiveClassCheckoutView(LiveClassStudentAPIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(
            {
                "paystack_enabled": paystack.checkout_enabled(),
                "recording_enabled": settings.LIVE_CLASS_RECORDING_ENABLED,
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(
        request=LiveClassCheckoutRequestSerializer,
        responses={201: LiveClassCheckoutResponseSerializer},
    )
    def post(self, request):
        if not request.user.has_registered_booking_name:
            raise serializers.ValidationError(
                {"detail": "Complete your registered first and last name before booking."}
            )
        serializer = LiveClassCheckoutRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            slot = TutorAvailabilitySlot.objects.select_related("tutor").get(
                pk=values["slot_id"],
                is_active=True,
            )
        except TutorAvailabilitySlot.DoesNotExist:
            return Response(
                {"detail": "This tutor slot is not available."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return self.checkout_response(
            slot=slot,
            topic=values["topic"],
            idempotency_key=values["idempotency_key"],
            payment_provider=values["payment_provider"],
            recording_agreed=values["recording_agreed"],
        )


class LiveClassCheckoutResumeView(LiveClassStudentAPIView):
    """Reopen the student's own unpaid checkout while its slot is still held."""

    @extend_schema(request=None, responses={201: LiveClassCheckoutResponseSerializer})
    def post(self, request, reference: str):
        booking = (
            LiveClassBooking.objects.select_related("slot", "slot__tutor")
            .filter(reference=reference, student=self.student)
            .first()
        )
        if booking is None:
            return Response({"detail": "Live-class booking not found."}, status=status.HTTP_404_NOT_FOUND)
        if payment_resumable_until(booking) is None:
            raise serializers.ValidationError({"detail": "This checkout can no longer be continued."})
        return self.checkout_response(
            slot=booking.slot,
            topic=booking.topic,
            idempotency_key=booking.idempotency_key,
            payment_provider=booking.payment_provider,
        )


class StudentUpcomingClassSerializer(serializers.Serializer):
    reference = serializers.CharField()
    status = serializers.CharField()
    topic = serializers.CharField()
    level = serializers.CharField()
    tutor = serializers.CharField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    zoom_join_url = serializers.URLField(allow_blank=True)


class StudentUpcomingClassesView(LiveClassStudentAPIView):
    """The student's own classes that have not ended, for their dashboard."""

    @extend_schema(responses={200: StudentUpcomingClassSerializer(many=True)})
    def get(self, request):
        now = timezone.now()
        bookings = (
            LiveClassBooking.objects.filter(holding_booking_q(now), student=self.student, slot__ends_at__gt=now)
            .select_related("slot", "slot__tutor")
            .order_by("slot__starts_at")[:20]
        )
        rows = [
            {
                "reference": booking.reference,
                "status": booking.status,
                "topic": booking.topic,
                "level": booking.level,
                "tutor": booking.slot.tutor_display_name,
                "starts_at": booking.slot.starts_at,
                "ends_at": booking.slot.ends_at,
                "zoom_join_url": student_zoom_link(booking),
            }
            for booking in bookings
        ]
        return Response(rows, headers={"Cache-Control": "private, no-store"})


class LiveClassBookingStatusView(LiveClassStudentAPIView):
    @extend_schema(responses={200: LiveClassBookingStatusSerializer})
    def get(self, request, reference: str):
        try:
            booking = LiveClassBooking.objects.select_related(
                "slot",
                "slot__tutor",
            ).get(
                reference=reference,
                student=request.user.student,
            )
        except LiveClassBooking.DoesNotExist:
            return Response(
                {"detail": "Live-class booking not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(
            {
                "booking_reference": booking.reference,
                "status": booking.status,
                "programme": booking.get_programme_display(),
                "subject": booking.get_subject_display(),
                "level": booking.level,
                "topic": booking.topic,
                "tutor": booking.slot.tutor_display_name,
                "starts_at": booking.slot.starts_at,
                "ends_at": booking.slot.ends_at,
                "duration_minutes": booking.slot.duration_hours * 60,
                "amount": booking.amount,
                "currency": booking.currency,
                "invoice_number": booking.invoice_number,
                "invoice_ready": bool(booking.confirmation_sent_at),
                "zoom_join_url": student_zoom_link(booking),
                "payment_resumable_until": payment_resumable_until(booking),
                "programme_code": booking.programme,
                "subject_code": booking.subject,
                "tutor_accepted": bool(
                    booking.tutor_answered_at and booking.status == LiveClassBooking.Status.PENDING_PAYMENT
                ),
                "tutor_answer_due": (
                    booking.hold_expires_at if booking.status == LiveClassBooking.Status.REQUESTED else None
                ),
                "tutor_unanswered": request_unanswered(booking),
                "decline_reason": booking.decline_reason,
                "will_be_recorded": bool(booking.recording_agreed_at),
                "recordings": recording_rows(watchable_recordings().filter(booking=booking)),
            }
        )


class StudentClassRecordingView(LiveClassStudentAPIView):
    @extend_schema(responses={200: ClassRecordingLinkSerializer})
    def get(self, request, reference: str, recording_id: int):
        return recording_link(recording_id, booking__reference=reference, booking__student=self.student)


class LiveClassInvoiceDownloadView(LiveClassStudentAPIView):
    @extend_schema(
        responses={
            (200, "application/pdf"): OpenApiTypes.BINARY,
            404: OpenApiResponse(description="Invoice not found for this student."),
            503: OpenApiResponse(description="Invoice storage is temporarily unavailable."),
        }
    )
    def get(self, request, reference: str):
        booking = LiveClassBooking.objects.filter(
            reference=reference,
            student=request.user.student,
            status=LiveClassBooking.Status.CONFIRMED,
            confirmation_sent_at__isnull=False,
        ).first()
        if booking is None or not booking.invoice_number:
            return Response({"detail": "Invoice not found."}, status=status.HTTP_404_NOT_FOUND)
        key = student_invoice_key(booking.student.supabase_user_id, booking.invoice_number)
        try:
            document = storages["student_private"].open(key, "rb")
        except (OSError, ValueError):
            return Response(
                {"detail": "Invoice is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        response = FileResponse(document, as_attachment=True, filename=f"{booking.invoice_number}.pdf")
        response["Cache-Control"] = "private, no-store"
        return response
