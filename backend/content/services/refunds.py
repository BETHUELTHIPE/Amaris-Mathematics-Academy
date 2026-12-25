"""Record a refund that was made by hand in PayFast, and bring the order and the student up to date."""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from content.models import Enrollment, LiveClassBooking, Payment, VideoRequest
from content.payment_models import PaymentWebhookEvent, Refund
from content.tutor_finance_models import TutorEarning

from .student_alerts import NEEDS_A_PERSON, alert_refunded, alert_tutor_order_cancelled, find_order


class RefundError(ValueError):
    pass


def refundable_events():
    """Payments that PayFast confirmed and that have no refund yet."""
    return PaymentWebhookEvent.objects.filter(payment_status="COMPLETE", verified_at__isnull=False, refund=None)


def refunded_amounts(student) -> dict[str, Decimal]:
    """The total refunded for each of this student's orders."""
    rows = Refund.objects.filter(student=student).order_by().values_list("order_reference").annotate(Sum("amount"))
    return dict(rows)


def refunded_amount(reference: str) -> Decimal | None:
    return Refund.objects.filter(order_reference=reference).aggregate(total=Sum("amount"))["total"]


def paid_the_order(event: PaymentWebhookEvent, order) -> bool:
    """False for a payment that came on top of, or could not be used for, the order."""
    return event.last_error_code == "" and order.paid_at is not None


def check_refund(event: PaymentWebhookEvent, amount: Decimal):
    """The order this payment was for, or an error a person can act on."""
    order = find_order(event.local_reference)
    if order is None:
        raise RefundError("This payment does not belong to an order on the website.")
    if amount <= 0:
        raise RefundError("Enter an amount above zero.")
    # The website does not keep what was paid when it differed from the price.
    if event.last_error_code != "tampered_amount" and amount > order.amount:
        raise RefundError(f"The order was R{order.amount:.2f}, so the refund cannot be more than that.")
    return order


@transaction.atomic
def record_refund(refund: Refund) -> Refund:
    """Save the refund, close the order when it should end, and tell the student and the tutor."""
    event = refundable_events().select_for_update(of=("self",)).filter(pk=refund.event_id).first()
    if event is None:
        raise RefundError("This payment was already refunded, or PayFast never confirmed it.")
    order = check_refund(event, refund.amount)
    order = type(order).objects.select_for_update().get(pk=order.pk)
    paid_order = paid_the_order(event, order)
    refund.closes_order = refund.closes_order and paid_order
    refund.student = order.student
    refund.order_reference = order.reference
    refund.save()
    if refund.closes_order:
        _close(order)
    elif not paid_order:
        _close_unfinished(order)
    # A payment that may be someone else's is reported to the super admins only.
    if event.last_error_code == "" or event.last_error_code in NEEDS_A_PERSON:
        alert_refunded(order, refund, extra=not paid_order)
    return refund


def _set_status(order, status) -> None:
    order.status = status
    order.save(update_fields=("status", "updated_at"))


def _close(order) -> None:
    if isinstance(order, Payment):
        _set_status(order, Payment.Status.REFUNDED)
        Enrollment.objects.filter(student=order.student, course=order.course).update(
            status=Enrollment.Status.CANCELLED, updated_at=timezone.now()
        )
    else:
        alert_tutor_order_cancelled(order)
        _set_status(order, type(order).Status.CANCELLED)
    # Money already sent to a tutor is never taken back here.
    states = TutorEarning.State
    TutorEarning.objects.filter(source_reference=order.reference, state__in=(states.HELD, states.READY)).update(
        state=states.REVERSED, updated_at=timezone.now()
    )


def _close_unfinished(order) -> None:
    """The refunded money could not be used, so stop saying that it is being checked."""
    if refundable_events().filter(local_reference=order.reference, last_error_code__in=NEEDS_A_PERSON).exists():
        return  # Another payment for this order still needs a person.
    if isinstance(order, Payment):
        if order.status == Payment.Status.PENDING:
            _set_status(order, Payment.Status.CANCELLED)
    elif isinstance(order, LiveClassBooking | VideoRequest) and order.status == type(order).Status.PAYMENT_REVIEW:
        _set_status(order, type(order).Status.CANCELLED)


def tutor_already_paid(refund: Refund) -> bool:
    return (
        refund.closes_order
        and TutorEarning.objects.filter(source_reference=refund.order_reference, state=TutorEarning.State.PAID).exists()
    )
