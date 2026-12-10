"""Protected student requests; only an intent is persisted without provider approval."""
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .live_class_views import LiveClassStudentAPIView
from .models import LiveClassBooking, StudentRescheduleRequest, TutorAvailabilitySlot
from .student_reschedule_candidate import RescheduleRequest, RescheduleUnavailable, request_paid_booking_move


class ReplacementSlotSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()


class PendingRequestSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    status = serializers.ChoiceField(choices=("pending_provider_verification", "review_window_closed"))
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()


class StudentRescheduleStateSerializer(serializers.Serializer):
    booking_reference = serializers.CharField()
    current_slot_id = serializers.IntegerField(min_value=1)
    eligible = serializers.BooleanField()
    pending = PendingRequestSerializer(allow_null=True)
    options = ReplacementSlotSerializer(many=True)


def _eligible(booking, now):
    return bool(
        booking.status == LiveClassBooking.Status.CONFIRMED
        and booking.gateway_verified_at
        and booking.paid_at
        and booking.invoice_number
        and booking.amount > 0
        and booking.slot.starts_at > now + timedelta(hours=24)
    )


def _state(booking):
    now = timezone.now()
    eligible = _eligible(booking, now)
    pending = booking.student_reschedule_requests.filter(cancelled_at__isnull=True).select_related("requested_slot").first()
    options = []
    if eligible and pending is None:
        conflicting = (
            LiveClassBooking.objects.filter(
                slot__tutor_id=booking.slot.tutor_id,
                slot__starts_at__lt=OuterRef("ends_at"),
                slot__ends_at__gt=OuterRef("starts_at"),
            ).exclude(pk=booking.pk)
            .filter(
                Q(status=LiveClassBooking.Status.CONFIRMED)
                | Q(status=LiveClassBooking.Status.PENDING_PAYMENT, hold_expires_at__gt=now)
                | Q(status=LiveClassBooking.Status.PENDING_PAYMENT, slot_id=OuterRef("pk"))
            )
        )
        options = list(TutorAvailabilitySlot.objects.filter(
            tutor_id=booking.slot.tutor_id, programme=booking.programme, subject=booking.subject,
            level=booking.level, starts_at__gt=now + timedelta(hours=24), is_active=True,
        ).exclude(pk=booking.slot_id).exclude(zoom_join_url="").annotate(
            duration=F("ends_at") - F("starts_at"), taken=Exists(conflicting),
        ).filter(duration=booking.slot.ends_at - booking.slot.starts_at, taken=False).order_by(
            "starts_at", "pk"
        ).values("id", "starts_at", "ends_at")[:30])
    state = {
        "booking_reference": booking.reference,
        "current_slot_id": booking.slot_id,
        "eligible": eligible,
        "pending": None,
        "options": options,
    }
    if pending:
        open_window = (
            eligible and pending.original_slot_id == booking.slot_id
            and pending.requested_slot.starts_at > now + timedelta(hours=24)
            and pending.requested_slot.is_active
        )
        state["pending"] = {
            "id": pending.pk,
            "status": "pending_provider_verification" if open_window else "review_window_closed",
            "starts_at": pending.requested_slot.starts_at,
            "ends_at": pending.requested_slot.ends_at,
        }
    return StudentRescheduleStateSerializer(state).data


class CancelRescheduleRequest(serializers.Serializer):
    request_id = serializers.IntegerField(min_value=1)


class StudentRescheduleRequestView(LiveClassStudentAPIView):
    def initial(self, request, *args, **kwargs):
        if not settings.STUDENT_RESCHEDULE_REQUESTS_ENABLED:
            raise Http404
        return super().initial(request, *args, **kwargs)

    def _booking(self, reference):
        return LiveClassBooking.objects.filter(reference=reference, student=self.student).select_related("slot").first()

    @staticmethod
    def _response(payload, code=200):
        return Response(payload, status=code, headers={"Cache-Control": "private, no-store"})

    @extend_schema(responses={200: StudentRescheduleStateSerializer, 404: OpenApiResponse(description="Booking not found.")})
    def get(self, request, reference):
        booking = self._booking(reference)
        if booking is None:
            return self._response({"detail": "Booking not found."}, 404)
        return self._response(_state(booking))

    @extend_schema(
        request=RescheduleRequest,
        responses={202: StudentRescheduleStateSerializer,
                   404: OpenApiResponse(description="Booking not found."),
                   409: OpenApiResponse(description="Replacement time unavailable or another request is open.")},
    )
    def post(self, request, reference):
        serializer = RescheduleRequest(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            pending = request_paid_booking_move(
                student_id=self.student.pk, reference=reference,
                previous_slot_id=serializer.validated_data["previous_slot_id"],
                next_slot_id=serializer.validated_data["slot_id"],
            )
        except RescheduleUnavailable:
            return self._response({"detail": "Refresh: the slot is no longer available or a request is already open."}, 409)
        if pending is None:
            return self._response({"detail": "Booking not found."}, 404)
        return self._response(_state(self._booking(reference)), 202)

    @extend_schema(request=CancelRescheduleRequest,
                   responses={200: StudentRescheduleStateSerializer, 404: OpenApiResponse(description="Booking not found."),
                              409: OpenApiResponse(description="The open request changed.")})
    def delete(self, request, reference):
        with transaction.atomic():
            booking = LiveClassBooking.objects.select_for_update(of=("self",)).filter(
                reference=reference, student=self.student,
            ).select_related("slot").first()
            if booking is None:
                return self._response({"detail": "Booking not found."}, 404)
            serializer = CancelRescheduleRequest(data=request.data)
            serializer.is_valid(raise_exception=True)
            now = timezone.now()
            affected = StudentRescheduleRequest.objects.filter(
                pk=serializer.validated_data["request_id"], booking=booking, cancelled_at__isnull=True,
            ).update(cancelled_at=now, updated_at=now)
            if not affected:
                return self._response({"detail": "The open request changed. Refresh and try again."}, 409)
        return self._response(_state(booking))
