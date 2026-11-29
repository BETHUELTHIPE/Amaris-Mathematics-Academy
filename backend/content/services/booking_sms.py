"""Deliver verified live-class booking alerts through Amazon SNS."""

import re
import unicodedata
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from content.models import BookingSmsDelivery, LiveClassBooking, TutorBookingSmsContact

GSM_TEXT = re.compile(r"[^A-Za-z0-9 .,:;!?@#%&*'\"()/+=<>-]")


def normalize_mobile(value: str) -> str:
    number = re.sub(r"[\s()-]", "", value or "")
    match = re.fullmatch(r"(?:0|\+27|0027)([678][0-9]{8})", number)
    return f"+27{match[1]}" if match else ""


def _plain_text(value: str) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", errors="ignore").decode()
    return " ".join(GSM_TEXT.sub(" ", text).split())


def booking_message(booking: LiveClassBooking, recipient: str) -> str:
    starts = timezone.localtime(booking.slot.starts_at, ZoneInfo("Africa/Johannesburg")).strftime("%d %b %Y %H:%M")
    heading = f"Amaris booking confirmed. {starts} SAST ({booking.slot.duration_hours}h). "
    detail = _plain_text(
        f"{booking.get_programme_display()} {booking.get_subject_display()} {booking.level}: {booking.topic}"
    )
    destination = {
        BookingSmsDelivery.Recipient.STUDENT: "Student Dashboard",
        BookingSmsDelivery.Recipient.TUTOR: "Tutor Dashboard",
        BookingSmsDelivery.Recipient.ADMIN: "Django Admin",
    }[recipient]
    footer = f". Ref {_plain_text(booking.reference)}. See {destination}."
    # Keep user-entered lesson details within two concatenated GSM segments.
    return heading + detail[: 300 - len(heading) - len(footer)].rstrip(" .") + footer


def queue_booking_sms(booking: LiveClassBooking) -> None:
    """Called inside the verified live gateway settlement transaction."""
    if settings.BOOKING_SMS_ENABLED:
        BookingSmsDelivery.objects.bulk_create(
            [
                BookingSmsDelivery(booking=booking, recipient=recipient)
                for recipient in BookingSmsDelivery.Recipient.values
            ],
            ignore_conflicts=True,
        )


def _save_outcome(delivery: BookingSmsDelivery, status: str, error: str = "", message_id: str = "") -> None:
    delivery.status = status
    delivery.last_error_code = error
    delivery.sns_message_id = message_id
    delivery.save(update_fields=("status", "last_error_code", "sns_message_id", "updated_at"))


def _recipient_mobile(delivery: BookingSmsDelivery) -> str:
    booking = delivery.booking
    if delivery.recipient == BookingSmsDelivery.Recipient.STUDENT:
        return booking.student.mobile if booking.student.is_active else ""
    if delivery.recipient == BookingSmsDelivery.Recipient.ADMIN:
        return settings.BOOKING_ADMIN_SMS_NUMBER
    if delivery.recipient != BookingSmsDelivery.Recipient.TUTOR:
        return ""
    return (
        TutorBookingSmsContact.objects.filter(
            tutor_id=booking.slot.tutor_id, tutor__is_active=True, tutor__groups__name="Tutors", enabled=True
        )
        .values_list("mobile", flat=True)
        .first()
        or ""
    )


def _claim_message(delivery_id: int) -> tuple[BookingSmsDelivery, str, str] | None:
    with transaction.atomic():
        delivery = (
            BookingSmsDelivery.objects.select_for_update(of=("self",))
            .select_related("booking__slot", "booking__student")
            .filter(pk=delivery_id, status=BookingSmsDelivery.Status.QUEUED)
            .first()
        )
        if not delivery:
            return None
        booking = delivery.booking
        if (
            booking.status != LiveClassBooking.Status.CONFIRMED
            or not booking.paid_at
            or not booking.gateway_verified_at
            or booking.slot.starts_at <= timezone.now()
        ):
            _save_outcome(delivery, BookingSmsDelivery.Status.SKIPPED, "booking_not_eligible")
            return None
        destination = normalize_mobile(_recipient_mobile(delivery))
        if not destination:
            _save_outcome(delivery, BookingSmsDelivery.Status.SKIPPED, "recipient_mobile_not_configured")
            return None

        # Persist this before calling SNS. A timeout or worker crash may happen
        # after acceptance, so an in-flight delivery must not be sent again.
        _save_outcome(delivery, BookingSmsDelivery.Status.SENDING)
        return delivery, destination, booking_message(booking, delivery.recipient)


def _sns() -> object:
    return boto3.client(
        "sns",
        region_name=settings.BOOKING_SMS_REGION,
        config=Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}),
    )


def deliver_queued_booking_sms() -> int:
    if not settings.BOOKING_SMS_ENABLED:
        return 0
    pending = list(
        BookingSmsDelivery.objects.filter(status=BookingSmsDelivery.Status.QUEUED)
        .order_by("created_at", "pk")
        .values_list("pk", flat=True)[:20]
    )
    if not pending:
        return 0
    sns = _sns()
    sent = 0
    for delivery_id in pending:
        message = _claim_message(delivery_id)
        if not message:
            continue
        delivery, destination, body = message
        try:
            result = sns.publish(
                PhoneNumber=destination,
                Message=body,
                MessageAttributes={
                    "AWS.SNS.SMS.SMSType": {"DataType": "String", "StringValue": "Transactional"},
                    "AWS.MM.SMS.OriginationNumber": {
                        "DataType": "String",
                        "StringValue": settings.BOOKING_SMS_ORIGINATION_NUMBER,
                    },
                },
            )
        except ClientError as error:
            status_code = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            status = BookingSmsDelivery.Status.FAILED if 400 <= status_code < 500 else BookingSmsDelivery.Status.REVIEW
            _save_outcome(
                delivery, status, "sns_rejected" if status == BookingSmsDelivery.Status.FAILED else "sns_uncertain"
            )
        except BotoCoreError:
            _save_outcome(delivery, BookingSmsDelivery.Status.REVIEW, "sns_uncertain")
        else:
            message_id = result.get("MessageId")
            if message_id:
                _save_outcome(delivery, BookingSmsDelivery.Status.ACCEPTED, message_id=message_id)
                sent += 1
            else:
                _save_outcome(delivery, BookingSmsDelivery.Status.REVIEW, "sns_missing_message_id")
    return sent
