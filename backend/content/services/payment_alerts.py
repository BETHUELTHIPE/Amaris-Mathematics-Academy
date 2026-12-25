"""Tell the super admins when PayFast took money that the website could not match to an order."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from content.payment_models import PaymentWebhookEvent

from .booking_admin_emails import super_admin_addresses
from .official_letterhead import official_letterhead_email

PAYMENTS_PER_EMAIL = 20
# PayFast repeats a notification that could not be checked, so give it time to succeed.
RETRY_GRACE = timedelta(hours=1)

REASONS = {
    "already_paid": "The student paid twice for the same order. The second payment needs a refund.",
    "course_already_paid": "The student paid twice for the same course. The second payment needs a refund.",
    "payment_requires_manual_resolution": (
        "The payment arrived after the order had ended. Arrange a new class or video, or refund it."
    ),
    "callback_window_expired": "The payment arrived long after the order was made. Refund it or open the course.",
    "tampered_amount": "The amount paid is not the price of the order.",
    "invalid_amount": "PayFast sent no readable amount.",
    "wrong_student": "The payment does not belong to the student who made the order.",
    "wrong_service": "The payment names a different course, class or video from the order.",
    "provider_reference_replay": "This PayFast payment does not match the one already saved for the order.",
    "provider_reference_mismatch": "The order already has a different PayFast payment.",
    "refunded_payment_is_immutable": "The order was already refunded.",
    "wrong_payment_provider": "The order was not made for payment through PayFast.",
    "invalid_callback": (
        "PayFast did not confirm this notification. If real payments show this, check that the merchant ID "
        "and passphrase on the website are the same as in PayFast."
    ),
    "verification_timeout": "PayFast did not answer when the website checked the payment.",
    "verification_network_failure": "The website could not check the payment with PayFast.",
}


def reason_in_words(code: str) -> str:
    return REASONS.get(code, "The payment was received but not finished.")


def payments_needing_attention(events: QuerySet[PaymentWebhookEvent]) -> QuerySet[PaymentWebhookEvent]:
    """Completed payments that did not give the student what they paid for."""
    states = PaymentWebhookEvent.State
    return events.filter(payment_status="COMPLETE", refund=None).filter(
        (Q(state__in=(states.REJECTED, states.PROCESSED)) & ~Q(last_error_code=""))
        | Q(state__in=(states.RECEIVED, states.RETRYABLE), created_at__lte=timezone.now() - RETRY_GRACE)
    )


def send_payment_alert(fallback: Callable[[], str]) -> int:
    """Send one email about every payment not yet reported, and return how many it lists."""
    with transaction.atomic():
        events = list(
            payments_needing_attention(PaymentWebhookEvent.objects.filter(alerted_at__isnull=True))
            .select_for_update(of=("self",), skip_locked=True)
            .order_by("pk")[:PAYMENTS_PER_EMAIL]
        )
        if not events:
            return 0
        recipients = super_admin_addresses(fallback)
        if not recipients:
            raise OSError("No super admin email address.")
        lines = ["PayFast reported these payments as complete, but the website could not finish them.", ""]
        base = settings.TUTOR_APPLICATION_ADMIN_BASE_URL.rstrip("/")
        for event in events:
            lines += [
                f"Order: {event.local_reference}",
                f"PayFast payment ID: {event.provider_reference}",
                f"Confirmed by PayFast: {'Yes' if event.verified_at else 'No'}",
                f"What happened: {reason_in_words(event.last_error_code)}",
            ]
            if base:
                link = reverse("admin:content_paymentwebhookevent_change", args=[event.pk])
                lines.append(f"Open in Amaris admin: {base}{link}")
            lines.append("")
        message = official_letterhead_email(
            subject=f"PayFast payments to check: {len(events)}",
            heading="PayFast payments to check",
            body_lines=lines[:-1],
            to=recipients,
        )
        if message.send(fail_silently=False) != 1:
            raise OSError("The mail server did not accept the payment alert.")
        PaymentWebhookEvent.objects.filter(pk__in=[event.pk for event in events]).update(alerted_at=timezone.now())
    return len(events)
