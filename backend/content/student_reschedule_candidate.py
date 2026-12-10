"""An unmounted student rescheduling candidate for isolated acceptance.

Do not mount this on a shared environment until durable notifications and
current timetable/Zoom behavior have passed release acceptance.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from .live_class_views import LiveClassStudentAPIView
from .models import LiveClassBooking, StudentRescheduleRequest, TutorAvailabilitySlot


class RescheduleUnavailable(Exception):
    """The replacement or current booking state no longer allows the move."""


def _process_slot_change(*, student_id, reference, previous_slot_id, next_slot_id, request_only):
    booking_hint = (
        LiveClassBooking.objects.filter(reference=reference, student_id=student_id)
        .values("pk", "slot_id")
        .first()
    )
    if booking_hint is None:
        return None
    if booking_hint["slot_id"] != previous_slot_id or previous_slot_id == next_slot_id:
        raise RescheduleUnavailable

    try:
        with transaction.atomic():
            # Stable lock sequence with checkout (slots -> tutor -> booking).
            # NOWAIT also avoids waiting on the legacy PayFast joined row lock.
            slots = {
                slot.pk: slot
                for slot in TutorAvailabilitySlot.objects.select_for_update(nowait=True)
                .filter(pk__in=(previous_slot_id, next_slot_id))
                .order_by("pk")
            }
            old = slots.get(previous_slot_id)
            new = slots.get(next_slot_id)
            if old is None or new is None or new.tutor_id != old.tutor_id:
                raise RescheduleUnavailable
            get_user_model().objects.select_for_update(nowait=True).get(pk=old.tutor_id)
            booking = LiveClassBooking.objects.select_for_update(nowait=True).filter(
                pk=booking_hint["pk"], student_id=student_id, slot_id=previous_slot_id,
            ).first()
            now = timezone.now()
            cutoff = now + timedelta(hours=24)
            if (
                booking is None
                or booking.status != LiveClassBooking.Status.CONFIRMED
                or not booking.gateway_verified_at
                or not booking.paid_at
                or not booking.invoice_number
                or booking.amount <= 0
                or old.starts_at <= cutoff
                or new.starts_at <= cutoff
                or not new.is_active
                or not new.zoom_join_url
                or (new.programme, new.subject, new.level) != (booking.programme, booking.subject, booking.level)
                or new.ends_at - new.starts_at != old.ends_at - old.starts_at
            ):
                raise RescheduleUnavailable
            competing = (
                LiveClassBooking.objects.filter(
                    slot__tutor_id=old.tutor_id,
                    slot__starts_at__lt=new.ends_at,
                    slot__ends_at__gt=new.starts_at,
                ).exclude(pk=booking.pk)
                .filter(
                    Q(status=LiveClassBooking.Status.CONFIRMED)
                    | Q(status=LiveClassBooking.Status.PENDING_PAYMENT, hold_expires_at__gt=now)
                    | Q(status=LiveClassBooking.Status.PENDING_PAYMENT, slot_id=new.pk)
                )
            )
            if request_only:
                pending = StudentRescheduleRequest.objects.filter(booking=booking, cancelled_at__isnull=True).first()
                if pending:
                    if pending.original_slot_id == old.pk and pending.requested_slot_id == new.pk:
                        return pending
                    raise RescheduleUnavailable
            if competing.exists():
                raise RescheduleUnavailable
            if request_only:
                return StudentRescheduleRequest.objects.create(booking=booking, original_slot=old, requested_slot=new)
            booking.slot = new
            booking.reminder_sent_at = None
            booking.save(update_fields=("slot", "reminder_sent_at", "updated_at"))
    except IntegrityError as exc:
        cause = exc.__cause__
        if getattr(getattr(cause, "diag", None), "constraint_name", None) != "liveclass_active_slot_unique":
            raise
        raise RescheduleUnavailable from exc
    except OperationalError as exc:
        if getattr(exc.__cause__, "sqlstate", None) != "55P03":
            raise
        raise RescheduleUnavailable from exc
    return booking


def move_paid_booking(**values):
    return _process_slot_change(**values, request_only=False)


def request_paid_booking_move(**values):
    return _process_slot_change(**values, request_only=True)


class RescheduleRequest(serializers.Serializer):
    previous_slot_id = serializers.IntegerField(min_value=1)
    slot_id = serializers.IntegerField(min_value=1)


class StudentRescheduleCandidateView(LiveClassStudentAPIView):
    """Included only by the disposable test URLConf, never the deployed routes."""

    def post(self, request, reference):
        serializer = RescheduleRequest(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            booking = move_paid_booking(
                student_id=self.student.pk,
                reference=reference,
                previous_slot_id=serializer.validated_data["previous_slot_id"],
                next_slot_id=serializer.validated_data["slot_id"],
            )
        except RescheduleUnavailable:
            return Response({"detail": "The booking or replacement slot is no longer eligible."}, status=409)
        if booking is None:
            return Response({"detail": "Booking not found."}, status=404)
        return Response({
            "booking_reference": booking.reference,
            "status": "rescheduled",
            "slot_id": booking.slot_id,
            "starts_at": booking.slot.starts_at,
            "ends_at": booking.slot.ends_at,
        })
