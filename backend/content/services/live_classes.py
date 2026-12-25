from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from amaris_cms.telemetry import trace_operation
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot, holding_booking_q

from .live_class_recordings import AGREEMENT_NEEDED
from .payments import (
    PAYFAST_SANDBOX_URL,
    NotificationResult,
    PayFastVerificationGateway,
    PaymentSecurityError,
    payfast_checkout,
    payfast_page_urls,
    payment_was_refunded,
    recorded_payfast_notification,
)

LIVE_CLASS_PRICE = Decimal("250.00")  # Per booked hour, not per session.

PAID_BOOKING_STATUSES = (LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED)

# An unpaid booking may be paid under a new PayFast transaction. A charge that arrives
# after the booking has ended goes to payment review and never claims the slot.
RETRYABLE_BOOKING_STATUSES = (
    LiveClassBooking.Status.PENDING_PAYMENT,
    LiveClassBooking.Status.CANCELLED,
    LiveClassBooking.Status.EXPIRED,
)


def _may_replace_attempt(booking: LiveClassBooking, gateway_status: str) -> bool:
    """A late failure of an earlier attempt must not cancel the attempt that replaced it."""
    return booking.status in RETRYABLE_BOOKING_STATUSES and gateway_status in {"PENDING", "COMPLETE"}


def payment_resumable_until(booking: LiveClassBooking):
    """When the student may reopen this unpaid checkout until, or None."""
    if (
        booking.status != LiveClassBooking.Status.PENDING_PAYMENT
        or booking.gateway_verified_at is not None  # PayFast is already processing a payment.
        or not booking.slot.is_active
    ):
        return None
    until = min(booking.hold_expires_at, booking.slot.starts_at)
    return until if until > timezone.now() else None


def price_for_live_class_slot(slot: TutorAvailabilitySlot) -> Decimal:
    hours = slot.duration_hours
    if not hours:
        raise PaymentSecurityError("This tutor slot has an invalid duration.")
    return LIVE_CLASS_PRICE * hours


@dataclass(frozen=True)
class LiveClassCheckoutSession:
    booking_reference: str
    gateway_url: str
    fields: dict[str, str]
    test_mode: bool = False


def create_live_class_checkout(
    *,
    student: StudentRecord,
    slot: TutorAvailabilitySlot,
    topic: str,
    idempotency_key: str,
    recording_agreed: bool = False,
) -> LiveClassCheckoutSession:
    key = idempotency_key.strip()
    cleaned_topic = " ".join(topic.split()).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", key):
        raise PaymentSecurityError("Invalid booking idempotency key.")
    if len(cleaned_topic) < 2 or len(cleaned_topic) > 180:
        raise PaymentSecurityError("Enter a class topic between 2 and 180 characters.")
    if not student.is_active:
        raise PaymentSecurityError("Inactive students cannot book live classes.")

    first_name = " ".join(student.first_name.split())
    last_name = " ".join(student.last_name.split())
    if (
        len(first_name) < 2
        or len(last_name) < 2
        or (first_name.casefold(), last_name.casefold()) == ("student", "learner")
    ):
        raise PaymentSecurityError("Complete your registered first and last name before booking.")
    now = timezone.now()
    reference = f"LCB-{key}"
    with transaction.atomic():
        locked_slot = TutorAvailabilitySlot.objects.select_for_update().select_related("tutor").get(pk=slot.pk)
        if not locked_slot.is_active or locked_slot.starts_at <= now:
            raise PaymentSecurityError("This tutor slot is no longer available.")
        if not locked_slot.zoom_join_url:
            raise PaymentSecurityError("This tutor slot is not ready for Zoom booking.")
        amount = price_for_live_class_slot(locked_slot)
        # Serialize checkouts for the same tutor to prevent two overlapping
        # published slots from both accepting a payment at the same time.
        get_user_model().objects.select_for_update().get(pk=locked_slot.tutor_id)
        overlapping_bookings = LiveClassBooking.objects.filter(
            holding_booking_q(now),
            slot__tutor_id=locked_slot.tutor_id,
            slot__starts_at__lt=locked_slot.ends_at,
            slot__ends_at__gt=locked_slot.starts_at,
        ).exclude(slot_id=locked_slot.pk)
        if overlapping_bookings.exists():
            raise PaymentSecurityError("This tutor is already booked for overlapping hours.")

        LiveClassBooking.objects.filter(
            slot=locked_slot,
            status=LiveClassBooking.Status.PENDING_PAYMENT,
            hold_expires_at__lte=now,
        ).update(status=LiveClassBooking.Status.EXPIRED)

        existing = LiveClassBooking.objects.filter(idempotency_key=key).first()
        if existing is not None:
            same_booking = (
                existing.student_id == student.pk
                and existing.slot_id == locked_slot.pk
                and existing.topic == cleaned_topic
            )
            if not same_booking:
                raise PaymentSecurityError("This booking key is already bound to another live class.")
            if existing.payment_provider != LiveClassBooking.PaymentProvider.PAYFAST:
                raise PaymentSecurityError("This checkout attempt has ended. Choose an available tutor time again.")
            if existing.amount != amount:
                raise PaymentSecurityError("The original booking duration or price has changed.")
            if existing.status == LiveClassBooking.Status.CONFIRMED:
                raise PaymentSecurityError("This live class is already confirmed.")
            if existing.status != LiveClassBooking.Status.PENDING_PAYMENT:
                raise PaymentSecurityError("This checkout attempt has ended. Choose an available tutor time again.")
            booking = existing
        else:
            if locked_slot.requested:
                # The tutor accepted one student's request, not an open slot.
                raise PaymentSecurityError("This tutor slot is no longer available.")
            if settings.LIVE_CLASS_RECORDING_ENABLED and not recording_agreed:
                raise PaymentSecurityError(AGREEMENT_NEEDED)
            if LiveClassBooking.objects.filter(
                slot=locked_slot,
                status__in=(
                    LiveClassBooking.Status.PENDING_PAYMENT,
                    LiveClassBooking.Status.CONFIRMED,
                ),
            ).exists():
                raise PaymentSecurityError("This tutor slot has already been booked.")
            try:
                booking = LiveClassBooking.objects.create(
                    reference=reference,
                    idempotency_key=key,
                    student=student,
                    slot=locked_slot,
                    programme=locked_slot.programme,
                    subject=locked_slot.subject,
                    level=locked_slot.level,
                    topic=cleaned_topic,
                    amount=amount,
                    currency="ZAR",
                    status=LiveClassBooking.Status.PENDING_PAYMENT,
                    recording_agreed_at=now if settings.LIVE_CLASS_RECORDING_ENABLED else None,
                )
            except IntegrityError as exc:
                raise PaymentSecurityError("This tutor slot has already been booked.") from exc

    return_url, cancel_url = payfast_page_urls(
        "PAYFAST_LIVE_CLASS_RETURN_URL", "/book-online-live-class/confirmation", "PAYFAST_LIVE_CLASS_CANCEL_URL"
    )
    gateway_url, fields = payfast_checkout(
        student=student,
        reference=booking.reference,
        amount=booking.amount,
        item_name=f"Amaris {locked_slot.duration_hours}-hour Zoom live class",
        service=booking.reference,
        return_url=return_url,
        cancel_url=cancel_url,
    )
    return LiveClassCheckoutSession(
        booking_reference=booking.reference,
        gateway_url=gateway_url,
        fields=fields,
        test_mode=gateway_url == PAYFAST_SANDBOX_URL,
    )


def _record_verified_charge(booking: LiveClassBooking, paid_at) -> None:
    booking.paid_at = paid_at
    if (
        booking.status != LiveClassBooking.Status.PENDING_PAYMENT
        or booking.hold_expires_at <= paid_at
        or booking.slot.starts_at <= paid_at
    ):
        # A late verified charge needs reconciliation and cannot claim a released slot.
        booking.status = LiveClassBooking.Status.PAYMENT_REVIEW
        return
    booking.status = LiveClassBooking.Status.CONFIRMED
    booking.invoice_number = f"INV-LIVE-{paid_at:%Y%m%d}-{booking.pk.hex[:10].upper()}"


def _decimal(value: object) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


@trace_operation("booking.payment_callback")
@recorded_payfast_notification
def process_live_class_notification(
    payload: Mapping[str, str],
    *,
    gateway: PayFastVerificationGateway,
) -> NotificationResult:
    reference = str(payload.get("m_payment_id", "")).strip()
    provider_reference = str(payload.get("pf_payment_id", "")).strip()
    gateway_status = str(payload.get("payment_status", "")).strip().upper()
    if not reference or not provider_reference or not gateway_status:
        return NotificationResult(False, "pending_payment", reason="missing_required_fields")

    try:
        booking = LiveClassBooking.objects.select_related("student", "slot").get(reference=reference)
    except LiveClassBooking.DoesNotExist:
        return NotificationResult(False, "pending_payment", reason="unknown_booking")

    if booking.payment_provider != LiveClassBooking.PaymentProvider.PAYFAST:
        return NotificationResult(False, booking.status, reason="wrong_payment_provider")

    if booking.status in PAID_BOOKING_STATUSES:
        if booking.provider_reference == provider_reference:
            return NotificationResult(True, booking.status, reason="duplicate_callback", duplicate=True)
        if gateway_status != "COMPLETE":
            return NotificationResult(False, booking.status, reason="provider_reference_replay", duplicate=True)
        # A second charge is still verified below, so staff learn that the student paid twice.

    try:
        verified = gateway.verify_notification(payload)
    except TimeoutError:
        return NotificationResult(
            False,
            booking.status,
            reason="verification_timeout",
            retryable=True,
        )
    except (ConnectionError, OSError):
        return NotificationResult(
            False,
            booking.status,
            reason="verification_network_failure",
            retryable=True,
        )
    if not verified:
        return NotificationResult(False, booking.status, reason="invalid_callback")

    def reject(reason: str) -> NotificationResult:
        return NotificationResult(False, booking.status, reason=reason, verified=True)

    if (
        booking.provider_reference
        and booking.provider_reference != provider_reference
        and not _may_replace_attempt(booking, gateway_status)
    ):
        return reject("already_paid" if booking.status in PAID_BOOKING_STATUSES else "provider_reference_replay")
    if (
        LiveClassBooking.objects.filter(
            payment_provider=LiveClassBooking.PaymentProvider.PAYFAST, provider_reference=provider_reference
        )
        .exclude(pk=booking.pk)
        .exists()
    ):
        return reject("provider_reference_replay")

    amount = _decimal(payload.get("amount_gross"))
    if amount is None or amount != booking.amount:
        return reject("tampered_amount")
    if str(payload.get("custom_str1", "")).strip() != str(booking.student.supabase_user_id):
        return reject("wrong_student")
    if str(payload.get("custom_str2", "")).strip() != booking.reference:
        return reject("wrong_service")

    with transaction.atomic():
        booking = LiveClassBooking.objects.select_for_update().select_related("student", "slot").get(pk=booking.pk)
        if booking.status in PAID_BOOKING_STATUSES:
            if booking.provider_reference == provider_reference:
                return NotificationResult(True, booking.status, reason="duplicate_callback", duplicate=True)
            return reject("already_paid" if gateway_status == "COMPLETE" else "provider_reference_replay")
        if (
            booking.provider_reference
            and booking.provider_reference != provider_reference
            and not _may_replace_attempt(booking, gateway_status)
        ):
            return reject("provider_reference_replay")
        if payment_was_refunded(provider_reference):
            # PayFast repeated an old notification. The refund already settled this payment.
            return NotificationResult(True, booking.status, duplicate=True, verified=True)
        if booking.status == LiveClassBooking.Status.PAYMENT_REVIEW:
            return NotificationResult(True, booking.status, reason="payment_requires_manual_resolution", duplicate=True)

        booking.provider_reference = provider_reference
        booking.gateway_verified_at = timezone.now()

        if gateway_status == "COMPLETE":
            _record_verified_charge(booking, timezone.now())
        elif gateway_status in {"FAILED", "CANCELLED"}:
            if booking.status == LiveClassBooking.Status.PENDING_PAYMENT:
                booking.status = LiveClassBooking.Status.CANCELLED

        booking.save(
            update_fields=(
                "provider_reference",
                "gateway_verified_at",
                "status",
                "paid_at",
                "invoice_number",
                "updated_at",
            )
        )
        if booking.status == LiveClassBooking.Status.CONFIRMED:
            from content.services.tutor_finance import record_live_class_sale

            record_live_class_sale(booking)

    return NotificationResult(
        True,
        booking.status,
        reason="payment_requires_manual_resolution" if booking.status == LiveClassBooking.Status.PAYMENT_REVIEW else "",
        verified=True,
    )
