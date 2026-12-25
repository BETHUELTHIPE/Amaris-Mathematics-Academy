"""Tell the student what is happening with an order at every step.

Paid orders, tutor answers and finished videos have their own emails. This covers the other steps:
sent to the tutor, still processing, failed, not finished, closed without payment, and money that
arrived but needs a person.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import DateTimeField, Exists, ExpressionWrapper, F, OuterRef, Q, Value
from django.db.models.functions import Concat
from django.utils import timezone

from content.models import LiveClassBooking, Payment, VideoRequest
from content.payment_models import PaymentWebhookEvent, Refund, StudentAlert

from .official_letterhead import official_letterhead_email

Order = Payment | LiveClassBooking | VideoRequest

REMIND_AFTER = timedelta(hours=1)
# Older unpaid orders are not worth an email, and none is sent for those made before this existed.
REMIND_WITHIN = timedelta(hours=24)
# Each failed try waits 5 minutes longer than the last, so a mail fault of several hours loses nothing.
MAX_ATTEMPTS = 20
RETRY_STEP = timedelta(minutes=5)

# Money PayFast confirmed that did not pay for the order. Reasons that mean the payment may be
# someone else's are left out: only the super admins are told about those.
NEEDS_A_PERSON = frozenset(
    {
        "already_paid",
        "course_already_paid",
        "payment_requires_manual_resolution",
        "callback_window_expired",
        "tampered_amount",
        "provider_reference_mismatch",
        "refunded_payment_is_immutable",
    }
)
PAID_TWICE = frozenset({"already_paid", "course_already_paid"})


def _describe(order: Order) -> tuple[str, str, str, str]:
    """Category, name in a sentence, status page and page to pay again."""
    if isinstance(order, Payment):
        return (
            "payment",
            f"the course {order.course.title}",
            f"/payments/pending?reference={order.reference}",
            f"/checkout/{order.course.slug}",
        )
    if isinstance(order, LiveClassBooking):
        page = f"/book-online-live-class/confirmation?reference={order.reference}"
        return "live_class", f"your live class on {order.topic}", page, page
    page = f"/request-a-video/confirmation?reference={order.reference}"
    return "video_request", f"your video on {order.topic}", page, page


def _alert(order: Order, step: str, title: str, message: str, *, pay_again: bool = False, details=None) -> bool:
    """Save one message for this step. Repeating the step never repeats the message."""
    category, _, status_page, pay_page = _describe(order)
    _, created = StudentAlert.objects.get_or_create(
        key=f"{order.reference}:{step}",
        defaults={
            "student": order.student,
            "recipient": order.student.email,
            "category": category,
            "title": title[:200],
            "message": message,
            "details": details or [f"Amount: R{order.amount:.2f}", f"Reference: {order.reference}"],
            "href": pay_page if pay_again else status_page,
        },
    )
    return created


def alert_booking_sent(booking: LiveClassBooking) -> None:
    due = timezone.localtime(booking.hold_expires_at)
    _alert(
        booking,
        "sent",
        "Your booking was sent to your tutor",
        f"We asked {booking.slot.tutor_display_name} to take your live class on {booking.topic}. The time is held "
        f"for you until {due:%A, %d %B %Y at %H:%M} SAST, and we will email you the answer. "
        "You pay only after your tutor accepts.",
    )


def alert_closed_unpaid(order: LiveClassBooking | VideoRequest) -> None:
    """The time to pay ran out."""
    if isinstance(order, LiveClassBooking):
        title = "Your class was not paid in time"
        message = (
            f"No payment was confirmed for your live class on {order.topic}, so the time was released. "
            "You can book again."
        )
    else:
        title = "Your video request was closed"
        message = (
            f"No payment was confirmed for your video on {order.topic} within 24 hours. You can send a new request."
        )
    _alert(
        order,
        "closed",
        title,
        f"{message} If money left your account, contact us with your reference and do not pay again.",
    )


def find_order(reference: str) -> Order | None:
    if reference.startswith("LCB-"):
        return LiveClassBooking.objects.select_related("student").filter(reference=reference).first()
    if reference.startswith("VRQ-"):
        return VideoRequest.objects.select_related("student").filter(reference=reference).first()
    return Payment.objects.select_related("student", "course").filter(reference=reference).first()


def alert_payfast_result(payload: Mapping[str, str], result) -> None:
    """Tell the student what PayFast reported, unless their order's own confirmation email does.

    PayFast repeats a notification until it is accepted, so this may run again for the same payment.
    """
    if not (result.accepted or result.verified):
        return
    gateway_status = str(payload.get("payment_status", "")).strip().upper()
    order = find_order(str(payload.get("m_payment_id", "")).strip())
    if order is None:
        return
    _, name, _, _ = _describe(order)
    payment_id = str(payload.get("pf_payment_id", "")).strip()[:100]
    if gateway_status == "COMPLETE":
        if result.reason in PAID_TWICE:
            _alert(
                order,
                f"twice:{payment_id}",
                "You paid twice",
                f"PayFast received a second payment for {name}. The first one already paid for it. "
                "Our team will contact you about a refund of the second payment. Please do not pay again.",
            )
        elif result.reason in NEEDS_A_PERSON:
            _alert(
                order,
                f"review:{payment_id}",
                "We received your payment and are checking it",
                f"PayFast received a payment for {name}, but we could not complete the order automatically. "
                "Our team will contact you to complete it or refund you. Please do not pay again.",
            )
    elif result.accepted and not result.duplicate:
        if gateway_status == "PENDING":
            _alert(
                order,
                f"processing:{payment_id}",
                "PayFast is processing your payment",
                f"Your payment for {name} is not complete yet. Some payments, such as an EFT, take longer. "
                "Please do not pay again. We will email you as soon as PayFast confirms it.",
            )
        elif gateway_status in {"FAILED", "CANCELLED"}:
            again = {
                Payment: "Your course is not open yet. You can try to pay again.",
                LiveClassBooking: "The time was released, so please book again.",
                VideoRequest: "The request was closed, so please send it again.",
            }[type(order)]
            _alert(
                order,
                f"failed:{payment_id}",
                "Your payment did not go through",
                f"PayFast did not complete your payment for {name}. {again} "
                "If money left your account, contact us with your reference before you pay again.",
                pay_again=True,
            )


def payment_needs_a_person(reference: str) -> bool:
    """True while PayFast confirmed money for this order that our team still has to match."""
    return PaymentWebhookEvent.objects.filter(
        local_reference=reference,
        payment_status="COMPLETE",
        verified_at__isnull=False,
        last_error_code__in=NEEDS_A_PERSON,
        refund=None,
    ).exists()


def alert_refunded(order: Order, refund: Refund, *, extra: bool) -> None:
    """Our team returned money in PayFast. An extra payment is one that did not pay for the order."""
    _, name, _, _ = _describe(order)
    paid = order.status not in {"pending", "cancelled", "failed", "refunded", "expired", "pending_payment"}
    if order.status == "payment_review":
        after = "We are still checking another payment for this order."
    elif extra:
        after = "Your order is still paid and nothing about it changes." if paid else "This order is closed."
    elif not refund.closes_order:
        after = "Your order stays open."
    else:
        after = {
            Payment: "Your access to the course has ended.",
            LiveClassBooking: "The class is cancelled.",
            VideoRequest: "The video request is closed.",
        }[type(order)]
    what = "your extra payment for" if extra and paid else "your payment for"
    _alert(
        order,
        f"refund:{refund.event_id}",
        "We refunded you",
        f"We refunded R{refund.amount:.2f} of {what} {name} through PayFast on {refund.refunded_on:%d %B %Y}. "
        f"It can take a few days to show in your account. {after}",
        details=[f"Refunded: R{refund.amount:.2f}", f"Reference: {order.reference}"],
    )


def alert_tutor_order_cancelled(order: LiveClassBooking | VideoRequest) -> None:
    """Tell the tutor to stop, when there is still work to stop."""
    tutor = order.slot.tutor if isinstance(order, LiveClassBooking) else order.assigned_tutor
    if isinstance(order, LiveClassBooking):
        if order.status != LiveClassBooking.Status.CONFIRMED or order.slot.starts_at <= timezone.now():
            return
        title = "A class was cancelled"
        starts_at = timezone.localtime(order.slot.starts_at)
        message = (
            f"The academy refunded the student, so your class on {order.topic} on "
            f"{starts_at:%A, %d %B %Y at %H:%M} SAST is cancelled."
        )
    else:
        if order.status in {VideoRequest.Status.READY, VideoRequest.Status.CANCELLED}:
            return
        title = "A video request was cancelled"
        message = f"The academy refunded the student, so please do not make the video on {order.topic}."
    if tutor is None or not tutor.is_active or not tutor.email:
        return
    StudentAlert.objects.get_or_create(
        key=f"{order.reference}:tutor-cancelled",
        defaults={
            "recipient": tutor.email,
            "category": _describe(order)[0],
            "title": title,
            "message": message,
            "details": [f"Reference: {order.reference}"],
        },
    )


def _without_alert(rows, step: str):
    sent = StudentAlert.objects.filter(key=Concat(OuterRef("reference"), Value(f":{step}")))
    return rows.filter(~Exists(sent), student__is_active=True).select_related("student")


def add_waiting_alerts() -> int:
    """Steps that no single request makes: unpaid for an hour, or moved on by staff in the admin."""
    now = timezone.now()
    Status = VideoRequest.Status
    started = {"created_at__lte": now - REMIND_AFTER, "created_at__gt": now - REMIND_WITHIN}
    added = 0

    paid = Payment.objects.filter(
        student=OuterRef("student"), course=OuterRef("course"), status__in=("paid", "refunded")
    )
    unpaid = Payment.objects.filter(status=Payment.Status.PENDING, gateway_verified_at=None, **started)
    for payment in _without_alert(unpaid.filter(~Exists(paid)), "unfinished").select_related("course")[:100]:
        added += _alert(
            payment,
            "unfinished",
            "Your course is waiting for payment",
            f"You started to buy the course {payment.course.title}, but no payment reached us. "
            "You can still pay. If you already paid, do not pay again and contact us with your reference.",
            pay_again=True,
        )

    videos = VideoRequest.objects.all()
    unpaid_videos = videos.filter(
        status=Status.PENDING_PAYMENT, gateway_verified_at=None, payment_expires_at__gt=now, **started
    )
    for video in _without_alert(unpaid_videos, "unfinished")[:100]:
        until = timezone.localtime(video.payment_expires_at)
        added += _alert(
            video,
            "unfinished",
            "Your video request is waiting for payment",
            f"Your request for a video on {video.topic} is kept until {until:%A, %d %B %Y at %H:%M} SAST. "
            "Pay before then to place it in the queue. If you already paid, do not pay again and contact us.",
        )

    moved = (
        (
            "assigned",
            Q(status=Status.TUTOR_ASSIGNED),
            "A tutor will make your video",
            "{tutor} will make your video on {topic}. We will tell you when recording starts.",
        ),
        (
            "checking",
            Q(status__in=(Status.PROCESSING, Status.REVIEW)),
            "Your video is recorded and being checked",
            "Your video on {topic} is recorded. We are preparing and checking it, and will email you when it is ready.",
        ),
    )
    for step, stage, title, message in moved:
        for video in _without_alert(videos.filter(stage), step).select_related("assigned_tutor")[:100]:
            added += _alert(video, step, title, message.format(tutor=video.tutor_display_name, topic=video.topic))

    assigned = (
        videos.filter(status__in=(Status.QUEUED, Status.TUTOR_ASSIGNED), assigned_tutor__is_active=True)
        .exclude(assigned_tutor__email="")
        .filter(
            ~Exists(
                StudentAlert.objects.filter(
                    key=Concat(OuterRef("reference"), Value(":tutor:"), OuterRef("assigned_tutor__username"))
                )
            )
        )
        .select_related("assigned_tutor")
    )
    for video in assigned[:100]:
        tutor = video.assigned_tutor
        if tutor is None:
            continue
        _, created = StudentAlert.objects.get_or_create(
            key=f"{video.reference}:tutor:{tutor.username}",
            defaults={
                "recipient": tutor.email,
                "category": "video_request",
                "title": "You have a paid video to make",
                "message": f"The academy chose you to make a video on {video.topic}. The student has paid for it.",
                "details": [
                    f"Class: {video.get_programme_display()} {video.get_subject_display()}, {video.level}",
                    f"Package: {video.get_request_type_display()}",
                    f"Reference: {video.reference}",
                ],
            },
        )
        added += created
    return added


def send_alert(alert: StudentAlert) -> None:
    site = str(getattr(settings, "PUBLIC_SITE_URL", "") or "").rstrip("/")
    lines = [alert.message, *alert.details]
    if site and alert.href:
        lines.append(f"Open: {site}{alert.href}")
    message = official_letterhead_email(
        subject=f"{alert.title} | Amaris", heading=alert.title, body_lines=lines, to=[alert.recipient]
    )
    if message.send(fail_silently=False) != 1:
        raise OSError("The mail server did not accept the alert.")


def send_waiting_alerts() -> int:
    """Email every alert once. One bad address never stops the others."""
    sent = 0
    due = ExpressionWrapper(Value(timezone.now()) - F("attempts") * Value(RETRY_STEP), DateTimeField())
    waiting = StudentAlert.objects.filter(
        Q(attempts=0) | Q(updated_at__lte=due),
        sent_at=None,
        attempts__lt=MAX_ATTEMPTS,
    )
    for alert_id in list(waiting.order_by("attempts", "pk").values_list("pk", flat=True)[:100]):
        with transaction.atomic():
            alert = waiting.select_for_update(of=("self",), skip_locked=True).filter(pk=alert_id).first()
            if alert is None:
                continue
            alert.attempts += 1
            try:
                send_alert(alert)
            except (OSError, ValueError) as exc:  # ValueError: an address that cannot be written.
                # The admin page shows it; the next runs try again.
                alert.last_error = type(exc).__name__
            else:
                alert.sent_at = timezone.now()
                alert.last_error = ""
                sent += 1
            alert.save(update_fields=["attempts", "last_error", "sent_at", "updated_at"])
    return sent
