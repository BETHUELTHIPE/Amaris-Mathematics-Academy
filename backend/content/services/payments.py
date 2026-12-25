from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import partial, wraps
from http.client import HTTPException
from typing import Protocol
from urllib.parse import quote_plus, urlsplit
from urllib.request import Request, urlopen

from django.db import DatabaseError, transaction
from django.db.models import Q
from django.utils import timezone

from content.metrics import observe_payment_webhook
from content.models import Course, Enrollment, Payment, StudentRecord
from content.payment_models import Invoice, NotificationOutbox, PaymentWebhookEvent, Refund, ServiceTicket

PAYFAST_SANDBOX_URL = "https://sandbox.payfast.co.za/eng/process"
PAYFAST_LIVE_URL = "https://www.payfast.co.za/eng/process"
PAYFAST_SANDBOX_VALIDATE_URL = "https://sandbox.payfast.co.za/eng/query/validate"
PAYFAST_LIVE_VALIDATE_URL = "https://www.payfast.co.za/eng/query/validate"
PAYFAST_SANDBOX_MERCHANT_ID = "10000100"
PAYFAST_SANDBOX_MERCHANT_KEY = "46f0cd694581a"
PAYFAST_SANDBOX_PASSPHRASE = "jt7NOE43FZPn"
# Local-development fallback only; deployed environments must set PUBLIC_SITE_URL.
DEFAULT_PUBLIC_SITE_URL = "http://localhost:3000"
PAYFAST_MINIMUM_AMOUNT = Decimal("5.00")  # PayFast refuses smaller payments.
PAYMENT_CANCELLED = "cancelled"
PAYMENT_WEBHOOK_MAX_AGE_HOURS = int(os.getenv("PAYMENT_WEBHOOK_MAX_AGE_HOURS", "168"))
# Restart an unpaid checkout well before its callback window closes.
CHECKOUT_REUSE_WINDOW = timedelta(hours=PAYMENT_WEBHOOK_MAX_AGE_HOURS / 2)


logger = logging.getLogger(__name__)
payfast_logger = logging.getLogger("amaris.payfast")


class PaymentSecurityError(ValueError):
    """Raised when a request conflicts with server-owned payment facts."""


class PayFastVerificationGateway(Protocol):
    def verify_notification(self, payload: Mapping[str, str]) -> bool:
        """Return True only after server-side PayFast verification succeeds."""


@dataclass(frozen=True)
class CheckoutSession:
    payment_reference: str
    gateway_url: str
    fields: dict[str, str]


@dataclass(frozen=True)
class NotificationResult:
    accepted: bool
    payment_status: str
    reason: str = ""
    retryable: bool = False
    duplicate: bool = False
    # True once PayFast itself confirmed the notification, even when it could not be matched to an order.
    verified: bool = False


def _payfast_mode() -> str:
    # Both names are used in managed deployments. Resolve them here so
    # checkout, ITN validation and synthetic acceptance use the same mode.
    configured_mode = os.getenv("PAYFAST_MODE", "").strip().lower()
    configured_env = os.getenv("PAYFAST_ENV", "").strip().lower()
    if configured_mode and configured_env and configured_mode != configured_env:
        raise PaymentSecurityError("PAYFAST_MODE and PAYFAST_ENV must agree when both are configured.")
    mode = configured_mode or configured_env or "sandbox"
    if mode not in {"sandbox", "live"}:
        raise PaymentSecurityError("PayFast environment must be sandbox or live.")
    return mode


def _payfast_credentials() -> tuple[str, str, str]:
    mode = _payfast_mode()
    if mode == "sandbox":
        merchant_id = os.getenv("PAYFAST_MERCHANT_ID", "").strip()
        merchant_key = os.getenv("PAYFAST_MERCHANT_KEY", "").strip()
        passphrase = os.getenv("PAYFAST_PASSPHRASE", PAYFAST_SANDBOX_PASSPHRASE).strip()
        if not merchant_id and not merchant_key:
            merchant_id, merchant_key = PAYFAST_SANDBOX_MERCHANT_ID, PAYFAST_SANDBOX_MERCHANT_KEY
            passphrase = passphrase or PAYFAST_SANDBOX_PASSPHRASE
        elif not merchant_id or not merchant_key:
            raise PaymentSecurityError("Set both the PayFast merchant ID and merchant key, or neither.")
    else:
        merchant_id = os.getenv("PAYFAST_MERCHANT_ID", "").strip()
        merchant_key = os.getenv("PAYFAST_MERCHANT_KEY", "").strip()
        passphrase = os.getenv("PAYFAST_PASSPHRASE", "").strip()
        if not merchant_id or not merchant_key:
            raise PaymentSecurityError("Live PayFast merchant credentials are not configured.")
        if not passphrase:
            raise PaymentSecurityError("Live PayFast payments need a passphrase.")
        if merchant_id == PAYFAST_SANDBOX_MERCHANT_ID:
            raise PaymentSecurityError("The PayFast sandbox merchant cannot take live payments.")
    return merchant_id, merchant_key, passphrase


def build_payfast_notify_url(api_url: str) -> str:
    """Build the ITN endpoint from either an API origin or an /api/v1 base URL."""
    normalized = api_url.strip().rstrip("/")
    if not normalized:
        return ""
    if normalized.endswith("/api/v1"):
        return f"{normalized}/payfast/itn/"
    return f"{normalized}/api/v1/payfast/itn/"


def _php_urlencode(value: str) -> str:
    """PayFast signs with PHP's urlencode, which also encodes '~', unlike quote_plus."""
    return quote_plus(value, safe="").replace("~", "%7E")


def _signature_parameter_string(fields: Mapping[str, str], passphrase: str = "") -> str:
    pairs: list[str] = []
    for key, raw_value in fields.items():
        if key == "signature":
            continue
        value = str(raw_value).strip()
        if value:
            pairs.append(f"{key}={_php_urlencode(value)}")
    if passphrase:
        pairs.append(f"passphrase={_php_urlencode(passphrase.strip())}")
    return "&".join(pairs)


def generate_payfast_signature(fields: Mapping[str, str], passphrase: str = "") -> str:
    return hashlib.md5(_signature_parameter_string(fields, passphrase).encode("utf-8")).hexdigest()


def _notification_parameter_string(payload: Mapping[str, str]) -> str:
    """Preserve PayFast's posted order, empty fields and exact ITN values.

    Checkout deliberately omits empty values; notification validation must
    include them.
    """
    return "&".join(f"{key}={_php_urlencode(str(value))}" for key, value in payload.items() if key != "signature")


def payfast_checkout(
    *,
    student: StudentRecord,
    reference: str,
    amount: Decimal,
    item_name: str,
    service: str,
    return_url: str,
    cancel_url: str,
) -> tuple[str, dict[str, str]]:
    """Return the PayFast address and signed fields for one server-priced order.

    Courses, live classes and requested videos all pay through here.
    """
    merchant_id, merchant_key, passphrase = _payfast_credentials()
    mode = _payfast_mode()
    if amount < PAYFAST_MINIMUM_AMOUNT:
        raise PaymentSecurityError(f"PayFast cannot take payments below R{PAYFAST_MINIMUM_AMOUNT}.")
    notify_url = os.getenv("PAYFAST_NOTIFY_URL", "").strip() or build_payfast_notify_url(
        os.getenv("PUBLIC_API_URL", "")
    )
    if mode == "live":
        for url in (return_url, cancel_url, notify_url):
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.netloc:
                raise PaymentSecurityError(
                    "Live PayFast return, cancel, and notification URLs must be configured for HTTPS."
                )
    values = {
        "merchant_id": merchant_id,
        "merchant_key": merchant_key,
        "return_url": f"{return_url}?reference={reference}",
        "cancel_url": f"{cancel_url}?reference={reference}",
        "notify_url": notify_url,
        "name_first": student.first_name[:100],
        "name_last": student.last_name[:100],
        "email_address": student.email[:100],
        "m_payment_id": reference,
        "amount": f"{amount:.2f}",
        "item_name": item_name[:100],
        "custom_str1": str(student.supabase_user_id),
        "custom_str2": service,
    }
    # The signature is made over trimmed values, so exactly those must be posted.
    fields = {key: value.strip() for key, value in values.items() if value.strip()}
    fields["signature"] = generate_payfast_signature(fields, passphrase)
    return PAYFAST_SANDBOX_URL if mode == "sandbox" else PAYFAST_LIVE_URL, fields


def payfast_page_urls(return_setting: str, return_path: str, cancel_setting: str) -> tuple[str, str]:
    """Pages PayFast sends the student back to; blank settings mean this website's own pages."""
    site_url = (os.getenv("PUBLIC_SITE_URL", "").strip() or DEFAULT_PUBLIC_SITE_URL).rstrip("/")
    return (
        os.getenv(return_setting, "").strip() or f"{site_url}{return_path}",
        os.getenv(cancel_setting, "").strip() or f"{site_url}/payments/cancelled",
    )


def _lock_checkout_attempts(reference: str) -> list[Payment]:
    """Lock every attempt at one purchase, first attempt first.

    Later attempts are "<reference>.2" and so on. "." cannot occur in a checkout
    key, so an attempt never belongs to another purchase.
    """
    root = reference.split(".", 1)[0]
    return list(
        Payment.objects.select_for_update()
        .filter(Q(reference=root) | Q(reference__startswith=f"{root}."))
        .order_by("created_at", "pk")
    )


def create_checkout(*, student: StudentRecord, course: Course, idempotency_key: str) -> CheckoutSession:
    """Create a server-priced, signed PayFast checkout without granting access."""

    key = idempotency_key.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", key):
        raise PaymentSecurityError("Invalid checkout idempotency key.")
    if not student.is_active:
        raise PaymentSecurityError("Inactive students cannot create checkout sessions.")
    if course.status != Course.Status.PUBLISHED or not course.is_published:
        raise PaymentSecurityError("Only published courses can be purchased.")

    reference = f"PF-{key}"
    with transaction.atomic():
        payment, created = Payment.objects.get_or_create(
            reference=reference,
            defaults={
                "student": student,
                "course": course,
                "provider": Payment.Provider.PAYFAST,
                "amount": course.price,
                "currency": "ZAR",
                "status": Payment.Status.PENDING,
            },
        )
        if not created:
            expected = (
                payment.student_id == student.pk
                and payment.course_id == course.pk
                and payment.provider == Payment.Provider.PAYFAST
                and payment.currency == "ZAR"
            )
            if not expected:
                raise PaymentSecurityError("Checkout idempotency key is already bound to a different purchase.")
            # The key is stable per student and course, so never send a settled purchase back to PayFast.
            attempts = _lock_checkout_attempts(reference)
            statuses = {attempt.status for attempt in attempts}
            if Payment.Status.PAID in statuses:
                raise PaymentSecurityError("This course is already paid for.")
            if Payment.Status.REFUNDED in statuses:
                raise PaymentSecurityError("This purchase was refunded. Contact the academy to buy the course again.")
            now = timezone.now()
            # Never offer another reference while PayFast is still processing one of them.
            processing = [
                attempt
                for attempt in attempts
                if attempt.status == Payment.Status.PENDING
                and attempt.gateway_verified_at is not None
                and attempt.created_at >= now - timedelta(hours=PAYMENT_WEBHOOK_MAX_AGE_HOURS)
            ]
            payment = processing[-1] if processing else attempts[-1]
            stale = payment.amount != course.price or payment.created_at < now - CHECKOUT_REUSE_WINDOW
            if stale and not processing:
                # An earlier attempt keeps its own price and remains payable, so a payment
                # already under way at PayFast is still honoured when it is confirmed.
                if payment.status == Payment.Status.PENDING:
                    payment.status = Payment.Status.CANCELLED
                    payment.save(update_fields=["status", "updated_at"])
                payment = Payment.objects.create(
                    reference=f"{reference}.{len(attempts) + 1}",
                    student=student,
                    course=course,
                    provider=Payment.Provider.PAYFAST,
                    amount=course.price,
                    currency="ZAR",
                    status=Payment.Status.PENDING,
                )

    return_url, cancel_url = payfast_page_urls("PAYFAST_RETURN_URL", "/payments/pending", "PAYFAST_CANCEL_URL")
    gateway_url, fields = payfast_checkout(
        student=student,
        reference=payment.reference,
        amount=payment.amount,
        item_name=course.title,
        service=course.slug,
        return_url=return_url,
        cancel_url=cancel_url,
    )
    return CheckoutSession(payment_reference=payment.reference, gateway_url=gateway_url, fields=fields)


class HttpPayFastVerificationGateway:
    """Validate PayFast ITN signatures and confirm the payload with PayFast."""

    def verify_notification(self, payload: Mapping[str, str]) -> bool:
        try:
            merchant_id, _, passphrase = _payfast_credentials()
        except PaymentSecurityError as exc:
            # A settings mistake must not lose the payment: PayFast sends it again after a 503.
            payfast_logger.error("payfast_itn verification_failed check=configuration")
            raise ConnectionError("PayFast is not configured correctly.") from exc
        if str(payload.get("merchant_id", "")).strip() != merchant_id:
            payfast_logger.warning("payfast_itn verification_failed check=merchant")
            return False
        supplied_signature = str(payload.get("signature", "")).strip().lower()
        if not supplied_signature:
            payfast_logger.warning("payfast_itn verification_failed check=missing_signature")
            return False
        parameter_string = _notification_parameter_string(payload)
        signature_material = parameter_string
        if passphrase:
            signature_material += "&passphrase=" + _php_urlencode(passphrase)
        expected_signature = hashlib.md5(signature_material.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(supplied_signature, expected_signature):
            payfast_logger.warning("payfast_itn verification_failed check=signature")
            return False

        encoded = parameter_string.encode("utf-8")
        validate_url = PAYFAST_SANDBOX_VALIDATE_URL if _payfast_mode() == "sandbox" else PAYFAST_LIVE_VALIDATE_URL
        request = Request(
            validate_url,
            data=encoded,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "text/plain"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=float(os.getenv("PAYFAST_VERIFY_TIMEOUT_SECONDS", "8"))) as response:
                valid = response.read().decode("utf-8").strip() == "VALID"
                if not valid:
                    payfast_logger.warning("payfast_itn verification_failed check=provider_response")
                return valid
        except TimeoutError:
            payfast_logger.warning("payfast_itn verification_failed check=provider_timeout")
            raise
        except (OSError, HTTPException, UnicodeDecodeError) as exc:
            payfast_logger.warning("payfast_itn verification_failed check=provider_network")
            raise ConnectionError("PayFast validation request failed.") from exc


def authoritative_payment_status(reference: str) -> str:
    """Return persisted backend state; browser redirects never change it."""

    return Payment.objects.only("status").get(reference=reference).status


def _payload_hash(payload: Mapping[str, str]) -> str:
    safe_payload = {str(key): str(value) for key, value in payload.items() if str(key).lower() != "signature"}
    encoded = json.dumps(safe_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _sanitized_payload(payload: Mapping[str, str]) -> dict[str, str]:
    allowed = ("m_payment_id", "pf_payment_id", "payment_status", "amount_gross", "custom_str1", "custom_str2")
    return {key: str(payload.get(key, "")) for key in allowed}


def _reject_event(event: PaymentWebhookEvent, code: str, *, verified: bool = False) -> NotificationResult:
    event.state = PaymentWebhookEvent.State.REJECTED
    event.last_error_code = code[:80]
    if verified:
        event.verified_at = timezone.now()
    event.save(update_fields=["state", "last_error_code", "verified_at", "updated_at"])
    return NotificationResult(False, Payment.Status.PENDING, reason=code, verified=verified)


def record_payfast_event(payload: Mapping[str, str], result: NotificationResult) -> None:
    """Keep what PayFast sent about a live class or video, and what was done with it."""
    provider_reference = str(payload.get("pf_payment_id", "")).strip()
    local_reference = str(payload.get("m_payment_id", "")).strip()
    gateway_status = str(payload.get("payment_status", "")).strip().upper()
    states = PaymentWebhookEvent.State
    with transaction.atomic():
        event, created = PaymentWebhookEvent.objects.select_for_update().get_or_create(
            provider=Payment.Provider.PAYFAST,
            provider_reference=provider_reference,
            payment_status=gateway_status,
            defaults={"local_reference": local_reference},
        )
        event.attempts += 1
        if event.state != states.PROCESSED and not (result.duplicate and not created):
            now = timezone.now()
            event.local_reference = local_reference
            event.payload_hash = _payload_hash(payload)
            event.last_error_code = "" if result.reason == "duplicate_callback" else result.reason[:80]
            if result.verified:
                event.verified_at = now
            if result.accepted:
                event.state = states.PROCESSED
                event.processed_at = now
            else:
                event.state = states.RETRYABLE if result.retryable else states.REJECTED
        event.save()


def recorded_payfast_notification(process):
    """Record every notification about a known order, so no payment goes missing without a trace."""

    @wraps(process)
    def wrapper(payload: Mapping[str, str], *, gateway: PayFastVerificationGateway) -> NotificationResult:
        result = process(payload, gateway=gateway)
        if result.reason in {"missing_required_fields", "unknown_booking", "unknown_video_request"}:
            payfast_logger.warning("payfast_itn not_recorded check=%s", result.reason)
        else:
            record_payfast_event(payload, result)
        _alert_student(payload, result)
        return result

    return wrapper


def payment_was_refunded(provider_reference: str) -> bool:
    return Refund.objects.filter(event__provider_reference=provider_reference).exists()


def _alert_student(payload: Mapping[str, str], result: NotificationResult) -> None:
    """A message that cannot be saved must not undo or repeat a payment that was processed."""
    from content.services.student_alerts import alert_payfast_result

    try:
        with transaction.atomic():
            alert_payfast_result(payload, result)
    except DatabaseError:
        payfast_logger.exception("payfast_itn student_alert_not_saved")


def alerted_payfast_notification(process):
    """Tell the student what became of a course payment."""

    @wraps(process)
    def wrapper(payload: Mapping[str, str], *, gateway: PayFastVerificationGateway) -> NotificationResult:
        result = process(payload, gateway=gateway)
        _alert_student(payload, result)
        return result

    return wrapper


def _mark_retryable(event: PaymentWebhookEvent, code: str) -> NotificationResult:
    event.state = PaymentWebhookEvent.State.RETRYABLE
    event.last_error_code = code[:80]
    event.save(update_fields=["state", "last_error_code", "updated_at"])
    return NotificationResult(False, Payment.Status.PENDING, reason=code, retryable=True)


def _fulfill_verified_payment(payment: Payment) -> None:
    enrollment, _ = Enrollment.objects.select_for_update().get_or_create(
        student=payment.student,
        course=payment.course,
        defaults={"status": Enrollment.Status.ACTIVE},
    )
    if enrollment.status not in {Enrollment.Status.ACTIVE, Enrollment.Status.COMPLETED}:
        enrollment.status = Enrollment.Status.ACTIVE
        enrollment.save(update_fields=["status", "updated_at"])

    if payment.enrollment_id != enrollment.pk:
        payment.enrollment = enrollment
        payment.save(update_fields=["enrollment", "updated_at"])

    invoice, invoice_created = Invoice.objects.get_or_create(
        payment=payment,
        defaults={
            "invoice_number": f"INV-{payment.reference}",
            "student": payment.student,
            "course": payment.course,
            "amount": payment.amount,
            "currency": payment.currency,
            "issued_at": payment.paid_at or timezone.now(),
        },
    )
    if (
        invoice.student_id != payment.student_id
        or invoice.course_id != payment.course_id
        or invoice.amount != payment.amount
        or invoice.currency != payment.currency
    ):
        raise PaymentSecurityError("Existing invoice does not match the verified payment.")

    if invoice_created or not invoice.pdf_storage_path:
        transaction.on_commit(partial(_queue_invoice_archive, invoice.pk))

    ticket, _ = ServiceTicket.objects.get_or_create(
        payment=payment,
        defaults={
            "enrollment": enrollment,
            "ticket_number": f"TKT-{payment.reference}",
            "status": ServiceTicket.Status.FULFILLED,
        },
    )
    if ticket.enrollment_id != enrollment.pk:
        raise PaymentSecurityError("Existing service ticket does not match the verified enrollment.")

    # Contract shares are snapshotted only for a server-verified payment with an enrollment.
    from content.services.tutor_finance import record_course_sale

    record_course_sale(payment)

    NotificationOutbox.objects.get_or_create(
        payment=payment,
        defaults={
            "event_type": "payment_success",
            "destination": payment.student.email,
            "status": NotificationOutbox.Status.QUEUED,
            "payload": {
                "payment_reference": payment.reference,
                "invoice_number": invoice.invoice_number,
                "ticket_number": ticket.ticket_number,
                "course": payment.course.title,
            },
        },
    )


@observe_payment_webhook("payfast")
@alerted_payfast_notification
def process_payfast_notification(
    payload: Mapping[str, str],
    *,
    gateway: PayFastVerificationGateway,
) -> NotificationResult:
    """Verify and process one PayFast ITN using backend-owned purchase facts.

    This is the only path in the payment service that can mark a payment paid
    and activate a service. A browser redirect or client-supplied success flag
    is deliberately insufficient. Unsettled checkout sessions also have a
    bounded callback acceptance window so very old references cannot be replayed.
    """

    local_reference = str(payload.get("m_payment_id", "")).strip()
    provider_reference = str(payload.get("pf_payment_id", "")).strip()
    gateway_status = str(payload.get("payment_status", "")).strip().upper()
    if not local_reference or not provider_reference or not gateway_status:
        return NotificationResult(False, Payment.Status.PENDING, reason="missing_required_fields")

    try:
        payment = Payment.objects.select_related("student", "course").get(reference=local_reference)
    except Payment.DoesNotExist:
        return NotificationResult(False, Payment.Status.PENDING, reason="unknown_payment")

    event, _ = PaymentWebhookEvent.objects.get_or_create(
        provider=Payment.Provider.PAYFAST,
        provider_reference=provider_reference,
        payment_status=gateway_status,
        defaults={"local_reference": local_reference},
    )
    event.attempts += 1
    event.local_reference = local_reference
    event.payload_hash = _payload_hash(payload)
    event.save(update_fields=["attempts", "local_reference", "payload_hash", "updated_at"])

    if event.state == PaymentWebhookEvent.State.PROCESSED:
        if event.payment_id == payment.pk:
            return NotificationResult(True, payment.status, reason="duplicate_callback", duplicate=True)
        return NotificationResult(False, payment.status, reason="provider_reference_replay", duplicate=True)

    try:
        verified = gateway.verify_notification(payload)
    except TimeoutError:
        return _mark_retryable(event, "verification_timeout")
    except (ConnectionError, OSError):
        return _mark_retryable(event, "verification_network_failure")

    if not verified:
        return _reject_event(event, "invalid_callback")

    if payment.status != Payment.Status.PAID:
        callback_age_seconds = max(0.0, (timezone.now() - payment.created_at).total_seconds())
        if callback_age_seconds > PAYMENT_WEBHOOK_MAX_AGE_HOURS * 3600:
            # Never opens the course, but PayFast confirmed the money, so staff are told about it.
            return _reject_event(event, "callback_window_expired", verified=True)

    try:
        callback_amount = Decimal(str(payload.get("amount_gross", "")))
    except (InvalidOperation, ValueError):
        return _reject_event(event, "invalid_amount", verified=True)

    if callback_amount != payment.amount:
        return _reject_event(event, "tampered_amount", verified=True)
    if str(payload.get("custom_str1", "")) != str(payment.student.supabase_user_id):
        return _reject_event(event, "wrong_student", verified=True)
    if str(payload.get("custom_str2", "")) != payment.course.slug:
        return _reject_event(event, "wrong_service", verified=True)
    if payment.provider != Payment.Provider.PAYFAST:
        return _reject_event(event, "wrong_provider", verified=True)

    status_map = {
        "PENDING": Payment.Status.PENDING,
        "COMPLETE": Payment.Status.PAID,
        "FAILED": Payment.Status.FAILED,
        "CANCELLED": PAYMENT_CANCELLED,
    }
    target_status = status_map.get(gateway_status)
    if target_status is None:
        return _reject_event(event, "unsupported_payment_status", verified=True)

    with transaction.atomic():
        attempts = _lock_checkout_attempts(payment.reference)
        locked_payment = Payment.objects.select_for_update().select_related("student", "course").get(pk=payment.pk)
        locked_event = PaymentWebhookEvent.objects.select_for_update().get(pk=event.pk)

        if locked_event.state == PaymentWebhookEvent.State.PROCESSED:
            return NotificationResult(True, locked_payment.status, reason="duplicate_callback", duplicate=True)

        if locked_event.payment_id not in (None, locked_payment.pk):
            return _reject_event(locked_event, "provider_reference_replay", verified=True)
        paid_elsewhere = any(item.pk != locked_payment.pk and item.status == Payment.Status.PAID for item in attempts)
        if paid_elsewhere and target_status == Payment.Status.PAID:
            # The course is already paid for. Keep the event for a refund, without a second invoice or earning.
            return _reject_event(locked_event, "course_already_paid", verified=True)
        if (
            target_status == Payment.Status.PAID
            and locked_payment.status == Payment.Status.PAID
            and locked_payment.provider_reference != provider_reference
        ):
            return _reject_event(locked_event, "course_already_paid", verified=True)
        # An unpaid attempt may be retried under a new PayFast transaction, but a late
        # failure of the earlier transaction must not undo the one now being processed.
        another_transaction = locked_payment.provider_reference not in ("", provider_reference)
        if another_transaction and (
            locked_payment.status == Payment.Status.PAID
            or (
                locked_payment.status == Payment.Status.PENDING
                and target_status in {Payment.Status.FAILED, PAYMENT_CANCELLED}
            )
        ):
            return _reject_event(locked_event, "provider_reference_mismatch", verified=True)
        if locked_payment.status == Payment.Status.REFUNDED:
            return _reject_event(locked_event, "refunded_payment_is_immutable", verified=True)

        if locked_payment.status == Payment.Status.PAID and locked_payment.gateway_verified_at:
            if target_status != Payment.Status.PAID:
                return _reject_event(locked_event, "paid_payment_is_immutable", verified=True)
        else:
            locked_payment.provider_reference = provider_reference
            locked_payment.status = target_status
            locked_payment.gateway_verified_at = timezone.now()
            locked_payment.verification_source = "payfast_server_verification"
            locked_payment.raw_response = _sanitized_payload(payload)
            if target_status == Payment.Status.PAID:
                locked_payment.paid_at = timezone.now()
            locked_payment.save(
                update_fields=[
                    "provider_reference",
                    "status",
                    "gateway_verified_at",
                    "verification_source",
                    "raw_response",
                    "paid_at",
                    "updated_at",
                ]
            )

        if target_status == Payment.Status.PAID:
            _fulfill_verified_payment(locked_payment)

        now = timezone.now()
        locked_event.payment = locked_payment
        locked_event.state = PaymentWebhookEvent.State.PROCESSED
        locked_event.last_error_code = ""
        locked_event.verified_at = now
        locked_event.processed_at = now
        locked_event.save(
            update_fields=[
                "payment",
                "state",
                "last_error_code",
                "verified_at",
                "processed_at",
                "updated_at",
            ]
        )

    return NotificationResult(True, target_status)


def _queue_invoice_archive(invoice_id: int) -> None:
    """Queue invoice archival without turning a broker outage into a payment rollback."""

    from content.tasks import archive_invoice_pdf_task

    try:
        archive_invoice_pdf_task.delay(invoice_id)
    except Exception:
        logger.exception("invoice_archive_enqueue_failed", extra={"invoice_id": invoice_id})
