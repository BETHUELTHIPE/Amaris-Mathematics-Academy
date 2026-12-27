import logging
import os
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from celery import shared_task
from django.apps import apps
from django.conf import settings
from django.core.cache import caches
from django.db import DatabaseError, transaction
from django.db.models import F, Q, QuerySet
from django.db.utils import InterfaceError, OperationalError
from django.utils import timezone

from content.models import BookingAdminEmail, LiveClassBooking, SiteSettings, VideoRequest
from content.payment_models import Invoice, NotificationOutbox
from content.services.booking_admin_emails import record_booking_event, save_email_copy, send_booking_email
from content.services.invoices import archive_invoice_pdf, mark_invoice_archive_failure
from content.services.live_class_recordings import (
    RECORDING_NOTICE,
    TUTOR_INSTRUCTION,
    classes_missing_a_video,
)
from content.services.official_letterhead import official_letterhead_email
from content.services.payment_alerts import send_payment_alert
from content.services.reconciliation import reconcile_verified_payments
from content.services.registration import update_register
from content.services.student_alerts import add_waiting_alerts, alert_closed_unpaid, send_waiting_alerts
from content.services.video_requests import video_request_eta, video_request_queue_position

# Celery autodiscovery imports content.tasks; register the finance jobs.
from . import (
    math_correction_notifications,  # noqa: F401
    math_correction_tasks,  # noqa: F401
    math_topic_tasks,  # noqa: F401
    parent_report_tasks,  # noqa: F401
    school_account_tasks,  # noqa: F401
    tutor_finance_tasks,  # noqa: F401
)
from .services.youtube_copy import perform_youtube_copy

logger = logging.getLogger(__name__)


@shared_task(ignore_result=True)
def upload_private_youtube_copy(copy_id: int) -> None:
    perform_youtube_copy(copy_id)


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def publish_scheduled_content(_self) -> dict[str, int]:
    now = timezone.now()
    published: dict[str, int] = {}
    for model_name in (
        "Page",
        "PageSection",
        "PricingPlan",
        "Testimonial",
        "FAQ",
        "Announcement",
        "VideoAsset",
        "Lesson",
        "ResourceAsset",
    ):
        model = apps.get_model("content", model_name)
        count = model.objects.filter(is_published=False, publish_at__isnull=False, publish_at__lte=now).update(
            is_published=True
        )
        published[model_name] = count

    course_model = apps.get_model("content", "Course")
    course_count = course_model.objects.filter(
        status=course_model.Status.REVIEW,
        publish_at__isnull=False,
        publish_at__lte=now,
    ).update(status=course_model.Status.PUBLISHED, is_published=True)
    published["Course"] = course_count
    if any(published.values()):
        transaction.on_commit(caches["public_content"].clear)
    return published


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def reconcile_payments(_self) -> None:
    reconcile_verified_payments()


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OSError,),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def deliver_transactional_email(_self) -> int:
    """Deliver the queued payment emails.

    A row remains queued if SMTP raises so Celery retry is safe. The
    transaction lock prevents multiple notification workers from sending the
    same outbox record concurrently.
    """

    delivered = 0
    failure: Exception | None = None
    queued = NotificationOutbox.objects.filter(status=NotificationOutbox.Status.QUEUED).order_by("created_at")
    # Visit each email once per run, so one bad address does not hold back the other students' confirmations.
    for outbox_id in list(queued.values_list("pk", flat=True)[:100]):
        try:
            delivered += _deliver_one_transactional_email(outbox_id)
        except Exception as exc:  # An invoice that cannot be made must not hold them back either.
            failure = failure or exc
    if failure is not None:
        raise failure
    return delivered


def _deliver_one_transactional_email(outbox_id: int) -> int:
    with transaction.atomic():
        outbox = (
            NotificationOutbox.objects.select_for_update(skip_locked=True)
            .select_related("payment", "payment__course")
            .filter(pk=outbox_id, status=NotificationOutbox.Status.QUEUED)
            .first()
        )
        if outbox is None:
            return 0

        payload = outbox.payload or {}
        course = str(payload.get("course") or outbox.payment.course.title)
        invoice_number = str(payload.get("invoice_number") or "")
        ticket_number = str(payload.get("ticket_number") or "")
        subject = f"Amaris payment confirmed — {course}"
        message = (
            "Your PayFast payment has been verified and your course access is active.\n\n"
            f"Course: {course}\n"
            f"Payment reference: {outbox.payment.reference}\n"
            f"Invoice: {invoice_number}\n"
            f"Ticket: {ticket_number}\n\n"
            "Log in to your Amaris student dashboard to continue learning."
        )
        invoice = outbox.payment.invoice
        email = official_letterhead_email(
            subject=subject,
            heading="Payment confirmed",
            body_lines=message.splitlines(),
            reference=invoice.invoice_number,
            to=[outbox.destination],
        )
        email.attach(f"{invoice.invoice_number}.pdf", archive_invoice_pdf(invoice), "application/pdf")
        sent = email.send(fail_silently=False)
        if sent != 1:
            raise OSError("Transactional email backend did not accept the message.")

        outbox.status = NotificationOutbox.Status.SENT
        outbox.save(update_fields=["status", "updated_at"])
        return 1


def _booking_when(booking: LiveClassBooking) -> str:
    starts_at = timezone.localtime(booking.slot.starts_at)
    return starts_at.strftime("%A, %d %B %Y at %H:%M")


def _send_live_class_message(
    booking: LiveClassBooking,
    *,
    subject: str,
    heading: str,
    body_lines: list[str],
    attach_invoice: bool = False,
    to_email: str | None = None,
    bcc: list[str] | None = None,
) -> None:
    message = official_letterhead_email(
        subject=subject,
        heading=heading,
        body_lines=body_lines,
        reference=booking.reference,
        to=[to_email or booking.student.email],
        bcc=bcc,
    )
    if attach_invoice and booking.invoice_number:
        message.attach(
            f"{booking.invoice_number}.pdf",
            archive_invoice_pdf(booking),
            "application/pdf",
        )
    sent = message.send(fail_silently=False)
    if sent != 1:
        raise OSError("Transactional email backend did not accept the live-class message.")


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OSError, OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def deliver_live_class_confirmation(_self) -> int:
    delivered = 0
    failed_delivery: OSError | None = None
    # Visit each pending booking once per batch so one bad mailbox does not
    # prevent other verified bookings from receiving their confirmations.
    booking_ids = list(_pending_live_class_confirmations().values_list("pk", flat=True)[:100])
    for booking_id in booking_ids:
        try:
            if _deliver_one_live_class_confirmation(booking_id):
                delivered += 1
        except OSError as exc:
            if failed_delivery is None:
                failed_delivery = exc
    if failed_delivery is not None:
        raise failed_delivery
    return delivered


def _pending_live_class_confirmations() -> QuerySet[LiveClassBooking]:
    pending = (
        Q(confirmation_sent_at__isnull=True)
        | Q(tutor_confirmation_sent_at__isnull=True)
        | Q(admin_confirmation_sent_at__isnull=True)
    )
    return (
        LiveClassBooking.objects.filter(
            status=LiveClassBooking.Status.CONFIRMED,
            gateway_verified_at__isnull=False,
            paid_at__isnull=False,
        )
        .filter(pending)
        .order_by("paid_at", "created_at")
    )


def _booking_admin_email() -> str:
    """Explicit operations mailbox, falling back to configured site contact."""
    configured = (getattr(settings, "BOOKING_ADMIN_EMAIL", "") or os.getenv("BOOKING_ADMIN_EMAIL", "")).strip()
    if configured:
        return configured
    site = SiteSettings.objects.first() or SiteSettings()
    return site.email


def _deliver_one_live_class_confirmation(booking_id: UUID | None = None) -> bool:
    """Send each role once, retaining successful role markers across retries.

    Only real gateway-verified bookings are eligible. Every recipient has a
    separately committed marker so a later SMTP failure does not replay emails
    already accepted for another recipient.
    """
    if booking_id is None:
        booking_id = _pending_live_class_confirmations().values_list("pk", flat=True).first()
    if booking_id is None:
        return False

    sent_any = False
    failed_delivery: OSError | None = None
    for role, marker in (
        ("student", "confirmation_sent_at"),
        ("tutor", "tutor_confirmation_sent_at"),
        ("admin", "admin_confirmation_sent_at"),
    ):
        with transaction.atomic():
            booking = (
                LiveClassBooking.objects.select_for_update()
                .select_related("student", "slot", "slot__tutor")
                .filter(
                    pk=booking_id,
                    status=LiveClassBooking.Status.CONFIRMED,
                    gateway_verified_at__isnull=False,
                    paid_at__isnull=False,
                )
                .first()
            )
            if booking is None:
                return sent_any
            if getattr(booking, marker) is not None:
                continue
            if not booking.invoice_number:
                raise OSError("Verified booking has no invoice reference.")

            student_lines = [
                f"Booking reference: {booking.reference}",
                f"Programme: {booking.get_programme_display()}",
                f"Subject: {booking.get_subject_display()}",
                f"Level: {booking.level}",
                f"Topic: {booking.topic}",
                f"Tutor: {booking.slot.tutor_display_name}",
                f"Date and time: {_booking_when(booking)}",
                f"Duration: {booking.slot.duration_hours} hour(s)",
                f"End time: {timezone.localtime(booking.slot.ends_at):%H:%M} SAST",
                f"Zoom link: {booking.slot.zoom_join_url}",
                f"Invoice: {booking.invoice_number}",
                f"Amount paid: R{booking.amount:.2f}",
                *([RECORDING_NOTICE] if booking.recording_agreed_at else []),
            ]
            operations_lines = [
                f"Student: {booking.student.first_name} {booking.student.last_name}",
                f"Student email: {booking.student.email}",
                f"Student mobile: {booking.student.mobile or 'Not provided'}",
                *(["This is a school teacher in training, not a learner."] if booking.student.is_teacher else []),
                *student_lines,
            ]
            if role == "student":
                recipient = booking.student.email
                subject = f"Amaris live class confirmed — {booking.reference}"
                heading = "Your Zoom live class is confirmed"
                lines = student_lines
            elif role == "tutor":
                recipient = booking.slot.tutor.email
                subject = f"Amaris tutor booking confirmed — {booking.reference}"
                heading = "A student has booked your live class"
                lines = [*operations_lines, *([TUTOR_INSTRUCTION] if booking.recording_agreed_at else [])]
            else:
                recipient = _booking_admin_email()
                subject = f"Amaris admin booking confirmed — {booking.reference}"
                heading = "Verified live-class booking — admin copy"
                lines = operations_lines

            if not recipient:
                if failed_delivery is None:
                    failed_delivery = OSError(f"Missing {role} email address for verified booking.")
                continue
            try:
                _send_live_class_message(
                    booking,
                    subject=subject,
                    heading=heading,
                    body_lines=lines,
                    attach_invoice=True,
                    to_email=recipient,
                )
            except OSError as exc:
                # One failing inbox must not prevent delivery to other roles.
                # Keep this recipient's marker empty; Celery retries it later.
                # Markers for already accepted roles are committed separately.
                if failed_delivery is None:
                    failed_delivery = exc
                continue
            setattr(booking, marker, timezone.now())
            if role == "student":
                booking.zoom_link_sent = booking.slot.zoom_join_url
            booking.save(update_fields=(marker, "zoom_link_sent", "updated_at"))
            sent_any = True
    if failed_delivery is not None:
        raise failed_delivery
    return sent_any


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OSError, OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def deliver_live_class_reminder(_self) -> int:
    return _deliver_each(_deliver_one_live_class_reminder)


def _deliver_each(deliver_one: Callable[[set], bool]) -> int:
    """Send every waiting message. One that fails is left for the next run and never stops the others."""
    delivered = 0
    failed: set = set()
    failure: Exception | None = None
    for _ in range(100):
        waiting_failures = len(failed)
        try:
            if not deliver_one(failed):
                break
            delivered += 1
        except Exception as exc:
            if len(failed) == waiting_failures:
                raise  # Not about one message, such as a lost database.
            failure = failure or exc
    if failure is not None:
        raise failure
    return delivered


def _deliver_one_live_class_reminder(failed: set) -> bool:
    now = timezone.now()
    with transaction.atomic():
        booking = (
            LiveClassBooking.objects.select_for_update(skip_locked=True)
            .select_related("student", "slot", "slot__tutor")
            .filter(
                status=LiveClassBooking.Status.CONFIRMED,
                confirmation_sent_at__isnull=False,
                reminder_sent_at__isnull=True,
                slot__starts_at__gt=now,
                slot__starts_at__lte=now + timedelta(minutes=30),
            )
            .exclude(pk__in=failed)
            .order_by("slot__starts_at")
            .first()
        )
        if booking is None:
            return False

        failed.add(booking.pk)  # Until it is sent.
        _send_live_class_message(
            booking,
            subject="Reminder: your Amaris Zoom class starts in 30 minutes",
            heading="Your live class starts soon",
            body_lines=[
                f"Topic: {booking.topic}",
                f"Tutor: {booking.slot.tutor_display_name}",
                f"Start time: {_booking_when(booking)}",
                f"Duration: {booking.slot.duration_hours} hour(s)",
                f"Zoom link: {booking.slot.zoom_join_url}",
                f"Booking reference: {booking.reference}",
                *([RECORDING_NOTICE] if booking.recording_agreed_at else []),
            ],
        )
        booking.reminder_sent_at = timezone.now()
        booking.save(update_fields=("reminder_sent_at", "updated_at"))
        failed.discard(booking.pk)
        return True


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def expire_live_class_holds(_self) -> int:
    now = timezone.now()
    with transaction.atomic():
        unanswered = list(
            LiveClassBooking.objects.select_for_update(of=("self",), skip_locked=True)
            .select_related("student", "slot", "slot__tutor")
            .filter(status=LiveClassBooking.Status.REQUESTED, hold_expires_at__lte=now)
        )
        LiveClassBooking.objects.filter(pk__in=[booking.pk for booking in unanswered]).update(
            status=LiveClassBooking.Status.EXPIRED
        )
        for booking in unanswered:
            record_booking_event(booking, BookingAdminEmail.Event.UNANSWERED)
    with transaction.atomic():
        unpaid = list(
            LiveClassBooking.objects.select_for_update(of=("self",), skip_locked=True)
            .select_related("student")
            .filter(status=LiveClassBooking.Status.PENDING_PAYMENT, hold_expires_at__lte=now)
        )
        LiveClassBooking.objects.filter(pk__in=[booking.pk for booking in unpaid]).update(
            status=LiveClassBooking.Status.EXPIRED
        )
        for booking in unpaid:
            alert_closed_unpaid(booking)
    return len(unanswered) + len(unpaid)


def _changed_zoom_links() -> QuerySet[LiveClassBooking]:
    """Paid classes whose link is no longer the one the student was emailed."""
    return (
        LiveClassBooking.objects.filter(
            status=LiveClassBooking.Status.CONFIRMED,
            gateway_verified_at__isnull=False,
            confirmation_sent_at__isnull=False,
            slot__ends_at__gt=timezone.now(),
        )
        .exclude(zoom_link_sent="")
        .exclude(slot__zoom_join_url="")
        .exclude(slot__zoom_join_url=F("zoom_link_sent"))
        .order_by("slot__starts_at")
    )


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OSError, OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def deliver_changed_zoom_links(_self) -> int:
    """Email a paid student, with a copy to the tutor, when their class gets another Zoom link."""
    delivered = 0
    failed_delivery: OSError | None = None
    for booking_id in list(_changed_zoom_links().values_list("pk", flat=True)[:100]):
        with transaction.atomic():
            booking = (
                _changed_zoom_links()
                .select_for_update(of=("self", "slot"), skip_locked=True)
                .select_related("student", "slot", "slot__tutor")
                .filter(pk=booking_id)
                .first()
            )
            if booking is None:
                continue
            tutor_email = booking.slot.tutor.email
            try:
                _send_live_class_message(
                    booking,
                    subject=f"New Zoom link for your Amaris class: {_booking_when(booking)}",
                    heading="Your class has a new Zoom link",
                    body_lines=[
                        "Please use this new link. The link we sent you before may no longer work.",
                        f"Zoom link: {booking.slot.zoom_join_url}",
                        f"Topic: {booking.topic}",
                        f"Tutor: {booking.slot.tutor_display_name}",
                        f"Date and time: {_booking_when(booking)}",
                        "The day and time of your class have not changed.",
                    ],
                    bcc=[tutor_email] if tutor_email else None,
                )
            except OSError as exc:
                failed_delivery = failed_delivery or exc
                continue
            booking.zoom_link_sent = booking.slot.zoom_join_url
            booking.save(update_fields=("zoom_link_sent", "updated_at"))
            delivered += 1
    if failed_delivery is not None:
        raise failed_delivery
    return delivered


def _pending_live_class_request_emails(marker: str) -> QuerySet[LiveClassBooking]:
    requests = LiveClassBooking.objects.filter(slot__requested=True, **{f"{marker}__isnull": True})
    if marker == "request_sent_at":
        return requests.filter(status=LiveClassBooking.Status.REQUESTED, hold_expires_at__gt=timezone.now())
    return requests.filter(
        Q(status=LiveClassBooking.Status.PENDING_PAYMENT, hold_expires_at__gt=timezone.now())
        | Q(status=LiveClassBooking.Status.DECLINED)
        | Q(status=LiveClassBooking.Status.EXPIRED, tutor_answered_at__isnull=True)
    )


def _live_class_request_email(booking: LiveClassBooking, marker: str) -> tuple[str, str, str, list[str]]:
    """Recipient, subject, heading and body for the tutor's request or the student's answer."""
    site = str(getattr(settings, "PUBLIC_SITE_URL", "") or "").rstrip("/")
    tutor = booking.slot.tutor_display_name
    when = _booking_when(booking)
    until = f"{timezone.localtime(booking.hold_expires_at):%A, %d %B %Y at %H:%M} SAST"
    lines = [
        f"Date and time: {when} SAST",
        f"Duration: {booking.slot.duration_hours} hour(s)",
        f"Class: {booking.get_programme_display()} {booking.get_subject_display()}, {booking.level}",
        f"Topic: {booking.topic}",
    ]
    booking_page = f"{site}/book-online-live-class/confirmation?reference={booking.reference}"
    if marker == "request_sent_at":
        return (
            booking.slot.tutor.email,
            f"You have been booked: {when}",
            "A student has booked you",
            [
                f"{booking.student.first_name} has booked you for {when}.",
                *(["This is a school teacher in training, not a learner."] if booking.student.is_teacher else []),
                *lines,
                f"Please accept or decline by {until}. The time is held for this student until then.",
                f"Accept or decline: {site}/tutor/dashboard#requests",
                "If you decline, please give the student a reason.",
            ],
        )
    if booking.status == LiveClassBooking.Status.PENDING_PAYMENT:
        return (
            booking.student.email,
            f"{tutor} accepted your class: {when}",
            "Your tutor accepted. Pay to confirm your class",
            [
                *lines,
                f"Amount: R{booking.amount:.2f}",
                f"Your time is held until {until}. Pay before then to confirm the class.",
                f"Pay now: {booking_page}",
            ],
        )
    declined = booking.status == LiveClassBooking.Status.DECLINED
    return (
        booking.student.email,
        f"{tutor} cannot take your class: {when}" if declined else f"No answer yet for your class: {when}",
        "Please choose another tutor or time",
        [
            (
                f"{tutor} declined this booking. Reason: {booking.decline_reason}"
                if declined
                else f"{tutor} did not answer in time, so this booking has ended."
            ),
            *lines,
            "You have not paid anything. You can book another tutor for the same time, or choose another time.",
            f"Book again: {booking_page}",
        ],
    )


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OSError, OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def deliver_live_class_requests(_self) -> int:
    """Tell tutors they have been booked, and students what the tutor answered."""
    delivered = 0
    failed_delivery: OSError | None = None
    for marker in ("request_sent_at", "answer_sent_at"):
        for booking_id in list(_pending_live_class_request_emails(marker).values_list("pk", flat=True)[:100]):
            with transaction.atomic():
                booking = (
                    _pending_live_class_request_emails(marker)
                    .select_for_update(of=("self",), skip_locked=True)
                    .select_related("student", "slot", "slot__tutor")
                    .filter(pk=booking_id)
                    .first()
                )
                if booking is None:
                    continue
                recipient, subject, heading, lines = _live_class_request_email(booking, marker)
                try:
                    if not recipient:
                        raise OSError("Missing email address for a live-class request.")
                    _send_live_class_message(
                        booking, subject=subject, heading=heading, body_lines=lines, to_email=recipient
                    )
                except OSError as exc:
                    # One failing inbox must not stop the others; this one is retried.
                    failed_delivery = failed_delivery or exc
                    continue
                setattr(booking, marker, timezone.now())
                booking.save(update_fields=(marker, "updated_at"))
                delivered += 1
    if failed_delivery is not None:
        raise failed_delivery
    return delivered


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def deliver_booking_admin_emails(_self) -> int:
    """Email the super admin about each booking, then keep a private copy in S3.

    The two steps have separate markers, so a storage failure never sends an email twice.
    """
    delivered = 0
    failure: Exception | None = None
    steps: list[tuple[str, QuerySet[BookingAdminEmail], Callable[[BookingAdminEmail, Callable[[], str]], None]]] = [
        ("sent_at", BookingAdminEmail.objects.filter(sent_at__isnull=True), send_booking_email)
    ]
    if settings.BOOKING_EMAIL_S3_BUCKET:
        unsaved = BookingAdminEmail.objects.filter(sent_at__isnull=False, s3_saved_at__isnull=True)
        steps.append(("s3_saved_at", unsaved, save_email_copy))
    for marker, waiting, deliver in steps:
        for email_id in list(waiting.order_by("pk").values_list("pk", flat=True)[:100]):
            with transaction.atomic():
                email = waiting.select_for_update(of=("self",), skip_locked=True).filter(pk=email_id).first()
                if email is None:
                    continue
                try:
                    deliver(email, _booking_admin_email)
                except (OSError, BotoCoreError, ClientError) as exc:
                    # Kept for the next run; the admin page shows what went wrong.
                    failure = failure or exc
                    email.last_error = type(exc).__name__
                else:
                    setattr(email, marker, timezone.now())
                    email.last_error = ""
                    delivered += 1
                email.save()
    if failure is not None:
        raise failure
    return delivered


@shared_task(bind=True, ignore_result=True)
def alert_payfast_payments(_self) -> int:
    """Tell the super admins about PayFast payments that need a person. A failed email waits for the next run."""
    return send_payment_alert(_booking_admin_email)


@shared_task(bind=True, ignore_result=True)
def deliver_student_alerts(_self) -> int:
    """Tell people their number and each step of an order. A failed email waits for the next run."""
    try:
        update_register()
    except DatabaseError:
        # A fault in the register must not hold back messages about payments. The next run tries again.
        logger.exception("register_update_failed")
    add_waiting_alerts()
    return send_waiting_alerts()


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OSError, OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def remind_tutors_to_upload_recordings(_self) -> int:
    """Email a tutor whose class ended without a video, at most three times."""
    if not settings.LIVE_CLASS_RECORDING_ENABLED:
        return 0
    sent = 0
    failure: OSError | None = None
    for booking_id in list(classes_missing_a_video().values_list("pk", flat=True)[:100]):
        with transaction.atomic():
            booking = (
                classes_missing_a_video()
                .select_for_update(of=("self",), skip_locked=True)
                .select_related("student", "slot", "slot__tutor")
                .filter(pk=booking_id)
                .first()
            )
            if booking is None or not booking.slot.tutor.email:
                continue
            try:
                _send_live_class_message(
                    booking,
                    subject=f"Upload the recording of your class — {booking.reference}",
                    heading="Please upload your class recording",
                    body_lines=[
                        f"Student: {booking.student.first_name} {booking.student.last_name}",
                        f"Topic: {booking.topic}",
                        f"Date and time: {_booking_when(booking)}",
                        "Open your tutor dashboard, find this booking and choose the MP4 video that Zoom saved.",
                        "Delete the copy on your computer once the upload is done.",
                    ],
                    to_email=booking.slot.tutor.email,
                )
            except OSError as exc:
                failure = failure or exc
                continue
            booking.recording_reminders += 1
            booking.save(update_fields=("recording_reminders", "updated_at"))
            sent += 1
    if failure is not None:
        raise failure
    return sent


def _send_video_request_message(
    request: VideoRequest,
    *,
    subject: str,
    heading: str,
    body_lines: list[str],
    attach_invoice: bool = False,
) -> None:
    message = official_letterhead_email(
        subject=subject,
        heading=heading,
        body_lines=body_lines,
        reference=request.ticket_number or request.reference,
        to=[request.student.email],
    )
    if attach_invoice and request.invoice_number:
        message.attach(
            f"{request.invoice_number}.pdf",
            archive_invoice_pdf(request),
            "application/pdf",
        )
    sent = message.send(fail_silently=False)
    if sent != 1:
        raise OSError("Transactional email backend did not accept the video-request message.")


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OSError, OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    retry_kwargs={"max_retries": 6},
)
def deliver_video_request_notifications(_self) -> int:
    return _deliver_each(_deliver_one_video_request_notification)


def _deliver_one_video_request_notification(failed: set) -> bool:
    with transaction.atomic():
        item = (
            VideoRequest.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("student", "assigned_tutor")
            .filter(status=VideoRequest.Status.QUEUED, confirmation_sent_at__isnull=True)
            .exclude(pk__in=failed)
            .order_by("queue_entered_at")
            .first()
        )
        event = "confirmation"
        if item is None:
            for candidate in (
                VideoRequest.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("student", "assigned_tutor")
                .filter(status=VideoRequest.Status.QUEUED, position_one_sent_at__isnull=True)
                .exclude(pk__in=failed)
                .order_by("queue_entered_at")[:25]
            ):
                if video_request_queue_position(candidate) == 1:
                    item = candidate
                    event = "position_one"
                    break
        if item is None:
            item = (
                VideoRequest.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("student", "assigned_tutor")
                .filter(status=VideoRequest.Status.RECORDING, recording_sent_at__isnull=True)
                .exclude(pk__in=failed)
                .order_by("updated_at")
                .first()
            )
            event = "recording"
        if item is None:
            item = (
                VideoRequest.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("student", "assigned_tutor")
                .filter(status=VideoRequest.Status.READY, ready_notification_sent_at__isnull=True)
                .exclude(pk__in=failed)
                .order_by("video_ready_at", "updated_at")
                .first()
            )
            event = "ready"
        if item is None:
            return False

        failed.add(item.pk)  # Until it is sent.
        if event == "confirmation":
            position = video_request_queue_position(item)
            eta_from, eta_to = video_request_eta(item)
            _send_video_request_message(
                item,
                subject=f"Amaris video request paid and queued — {item.ticket_number}",
                heading="Your requested video is in the paid queue",
                body_lines=[
                    f"Ticket: {item.ticket_number}",
                    f"Package: {item.get_request_type_display()}",
                    f"Topic: {item.topic}",
                    f"Queue position: {position}",
                    f"Estimated ready window: {eta_from} to {eta_to}",
                    "The estimate is a planning range, not a delivery guarantee.",
                    "Track progress securely from your Amaris dashboard.",
                ],
                attach_invoice=True,
            )
            item.confirmation_sent_at = timezone.now()
            item.save(update_fields=("confirmation_sent_at", "updated_at"))
        elif event == "position_one":
            _send_video_request_message(
                item,
                subject=f"Your Amaris video request is next — {item.ticket_number}",
                heading="Your video request is next in the queue",
                body_lines=[
                    f"Ticket: {item.ticket_number}",
                    f"Topic: {item.topic}",
                    "A tutor will begin the recording workflow when the current recording is complete.",
                ],
            )
            item.position_one_sent_at = timezone.now()
            item.save(update_fields=("position_one_sent_at", "updated_at"))
        elif event == "recording":
            _send_video_request_message(
                item,
                subject=f"Recording started — {item.ticket_number}",
                heading="Your requested lesson is being recorded",
                body_lines=[
                    f"Ticket: {item.ticket_number}",
                    f"Tutor: {item.tutor_display_name}",
                    f"Topic: {item.topic}",
                    "We will notify you after processing and quality review are complete.",
                ],
            )
            item.recording_sent_at = timezone.now()
            item.save(update_fields=("recording_sent_at", "updated_at"))
        else:
            _send_video_request_message(
                item,
                subject=f"Your Amaris video is ready — {item.ticket_number}",
                heading="Your requested video is ready",
                body_lines=[
                    f"Ticket: {item.ticket_number}",
                    f"Topic: {item.topic}",
                    "Sign in to your Amaris dashboard to watch it securely.",
                    "The video is assigned to your account and must not be shared.",
                ],
            )
            item.ready_notification_sent_at = timezone.now()
            item.save(update_fields=("ready_notification_sent_at", "updated_at"))
        failed.discard(item.pk)
        return True


@shared_task(
    bind=True,
    ignore_result=True,
    autoretry_for=(OperationalError, InterfaceError, OSError, BotoCoreError, ClientError),
    retry_backoff=True,
    retry_kwargs={"max_retries": 6},
)
def expire_unpaid_video_requests(_self) -> int:
    expired = list(
        VideoRequest.objects.filter(
            status=VideoRequest.Status.PENDING_PAYMENT,
            payment_expires_at__lte=timezone.now(),
        ).prefetch_related("documents")[:100]
    )
    from .services.video_requests import video_request_document_storage

    count, failure = 0, None
    for item in expired:
        try:
            with transaction.atomic():
                locked = VideoRequest.objects.select_for_update().get(pk=item.pk)
                if locked.status != VideoRequest.Status.PENDING_PAYMENT or locked.payment_expires_at > timezone.now():
                    continue
                # Payment callbacks lock this same row. Recheck before touching
                # storage so a verified payment cannot lose its supporting files.
                # Retain metadata if storage fails so the next task can retry.
                for document in locked.documents.all():
                    video_request_document_storage(document.storage_path).delete(document.storage_path)
                locked.documents.all().delete()
                locked.status = VideoRequest.Status.CANCELLED
                locked.save(update_fields=("status", "updated_at"))
                alert_closed_unpaid(locked)
                count += 1
        except Exception as error:  # one request whose files can't be removed must not hold up the others
            failure = error
    if failure:
        raise failure
    return count


@shared_task(bind=True, ignore_result=True, max_retries=6)
def archive_invoice_pdf_task(self, invoice_id: int) -> str:
    """Generate and archive one verified paid invoice in private Supabase Storage."""

    try:
        return archive_invoice_pdf(invoice_id)
    except Exception as exc:
        mark_invoice_archive_failure(invoice_id, exc)
        countdown = min(300, 2 ** min(self.request.retries + 1, 8))
        raise self.retry(exc=exc, countdown=countdown) from exc


@shared_task(bind=True, ignore_result=True)
def archive_missing_invoice_pdfs(_self) -> int:
    """Recovery sweep for verified invoices whose PDF was not archived yet."""

    invoice_ids = list(
        Invoice.objects.filter(
            payment__status="paid",
            payment__gateway_verified_at__isnull=False,
            pdf_storage_path="",
        )
        .order_by("issued_at")
        .values_list("pk", flat=True)[:100]
    )
    queued = 0
    for invoice_id in invoice_ids:
        try:
            archive_invoice_pdf_task.delay(invoice_id)
            queued += 1
        except Exception:
            continue
    return queued


@shared_task(ignore_result=True)
def deliver_tutor_application_admin_notices() -> int:
    from content.services.tutor_admin_notifications import deliver_admin_notice

    delivered = 0
    for _ in range(50):
        result = deliver_admin_notice()
        if result is None:
            break
        delivered += int(result)
    return delivered


@shared_task(ignore_result=True)
def deliver_tutor_application_acknowledgements() -> int:
    from content.services.tutor_applications import deliver_application_acknowledgement

    delivered = 0
    for _ in range(50):
        count = deliver_application_acknowledgement()
        delivered += count
        if not count:
            break
    return delivered


@shared_task(ignore_result=True)
def deliver_enquiry_replies() -> int:
    from content.services.enquiry_autoreply import deliver_next_reply

    delivered = 0
    for _ in range(10):
        sent = deliver_next_reply()
        if sent is None:
            break
        delivered += int(sent)
    return delivered


@shared_task(ignore_result=True)
def replicate_private_homework() -> int:
    """Periodically process durable pending backups, including legacy promotion."""
    from content.services.homework_storage import pending_homework, replicate_one

    ids = list(
        pending_homework(timezone.now()).order_by("homework_backup_retry_at", "pk").values_list("pk", flat=True)[:5]
    )
    return sum(replicate_one(pk) for pk in ids)


@shared_task(ignore_result=True)
def deliver_tutor_personnel_forms() -> int:
    from content.services.tutor_personnel import deliver_one
    from content.tutor_personnel_models import TutorPersonnelRecord

    ids = list(
        TutorPersonnelRecord.objects.filter(
            submitted_at__isnull=False, emailed_at__isnull=True, retry_at__lte=timezone.now()
        )
        .order_by("retry_at")
        .values_list("pk", flat=True)[:5]
    )
    return sum(deliver_one(pk) for pk in ids)


@shared_task(ignore_result=True)
def deliver_math_lesson_notices() -> int:
    from .math_lesson_watch_notices import send_watch_notices

    return send_watch_notices()
