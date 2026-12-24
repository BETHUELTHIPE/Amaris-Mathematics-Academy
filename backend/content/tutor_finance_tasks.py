"""Scheduled reconciliation and receipts; this worker never initiates a bank transfer."""

from celery import shared_task
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from content.models import LiveClassBooking, Payment, VideoRequest
from content.services.official_letterhead import official_letterhead_email
from content.services.tutor_finance import (
    record_course_sale,
    record_existing_video_sale,
    record_live_class_sale,
    refresh_eligible_earnings,
)
from content.services.tutor_monthly_reports import create_due_reports, send_report
from content.tutor_finance_models import TutorEarning, TutorMonthlyReport, TutorPayout


@shared_task(ignore_result=True)
def reconcile_tutor_earnings():
    """Repair missing ledger rows and apply delivery/settlement safeguards."""
    # Bounded batches; idempotent unique source keys protect against callback replay.
    for payment in (
        Payment.objects.filter(status=Payment.Status.PAID, gateway_verified_at__isnull=False)
        .select_related("student", "course")
        .order_by("-paid_at")[:200]
    ):
        if not TutorEarning.objects.filter(service="course", source_reference=payment.reference).exists():
            record_course_sale(payment)
    for booking in (
        LiveClassBooking.objects.filter(
            status__in=[LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED],
            gateway_verified_at__isnull=False,
        )
        .select_related("student", "slot")
        .order_by("-paid_at")[:200]
    ):
        if not TutorEarning.objects.filter(service="live_class", source_reference=booking.reference).exists():
            record_live_class_sale(booking)
    for order in VideoRequest.objects.filter(
        status__in=[
            VideoRequest.Status.QUEUED,
            VideoRequest.Status.TUTOR_ASSIGNED,
            VideoRequest.Status.RECORDING,
            VideoRequest.Status.PROCESSING,
            VideoRequest.Status.REVIEW,
            VideoRequest.Status.READY,
        ],
        gateway_verified_at__isnull=False,
        paid_at__isnull=False,
        assigned_tutor__isnull=False,
    ).order_by("-paid_at")[:200]:
        if not TutorEarning.objects.filter(service="video", source_reference=order.reference).exists():
            record_existing_video_sale(order)

    # Refund and cancellation corrections MUST NOT silently claw back a bank transfer.
    for earning in TutorEarning.objects.filter(state__in=[TutorEarning.State.HELD, TutorEarning.State.READY]):
        reversed_source = (
            (
                earning.service == "course"
                and Payment.objects.filter(reference=earning.source_reference, status=Payment.Status.REFUNDED).exists()
            )
            or (
                earning.service == "video"
                and VideoRequest.objects.filter(
                    reference=earning.source_reference, status=VideoRequest.Status.CANCELLED
                ).exists()
            )
            or (
                earning.service == "live_class"
                and LiveClassBooking.objects.filter(
                    reference=earning.source_reference, status=LiveClassBooking.Status.CANCELLED
                ).exists()
            )
        )
        if reversed_source:
            TutorEarning.objects.filter(
                pk=earning.pk, state__in=[TutorEarning.State.HELD, TutorEarning.State.READY]
            ).update(state=TutorEarning.State.REVERSED, updated_at=timezone.now())
    return refresh_eligible_earnings()


@shared_task(
    bind=True, ignore_result=True, autoretry_for=(OSError,), retry_backoff=True, retry_kwargs={"max_retries": 5}
)
def email_tutor_payout_receipt(_self):
    """Send a receipt only after a verified provider or audited manual bank settlement."""
    with transaction.atomic():
        payout = (
            TutorPayout.objects.select_for_update(skip_locked=True)
            .select_related("earning", "earning__tutor")
            .filter(state=TutorPayout.State.PAID, confirmed_at__isnull=False, receipt_emailed_at__isnull=True)
            .filter(
                ~Q(provider_name=TutorPayout.MANUAL_PROVIDER)
                | Q(recorded_at__isnull=False, recorded_by__isnull=False, earning__state=TutorEarning.State.PAID)
            )
            .exclude(provider_reference="")
            .exclude(earning__tutor__email="")
            .order_by("confirmed_at")
            .first()
        )
        if payout is None:
            return 0
        tutor = payout.earning.tutor
        if not tutor.email:
            return 0
        manual = payout.provider_name == TutorPayout.MANUAL_PROVIDER
        confirmation = (
            "Amaris recorded your EFT after checking the settled bank transfer."
            if manual
            else "Your tutor payout has been confirmed by the payment provider."
        )
        message = official_letterhead_email(
            subject="Amaris tutor payment confirmation",
            heading="Tutor payment confirmation",
            body_lines=(
                f"Dear {tutor.get_full_name().strip() or tutor.get_username()},\n\n"
                f"{confirmation}\n"
                f"Service: {payout.earning.get_service_display()}\n"
                f"Service reference: {payout.earning.source_reference}\n"
                f"Amount paid: R {payout.earning.tutor_amount:.2f}\n"
                f"Provider: {payout.provider_name}\n"
                f"Transfer reference: {payout.provider_reference}\n"
                f"Payment date: {timezone.localtime(payout.confirmed_at):%d %B %Y}\n"
                f"Destination account: ****{payout.bank_last_four}\n\n"
                "This confirmation was issued after settlement was verified.\n"
                "Amaris Mathematics Academy"
            ).splitlines(),
            reference=payout.earning.source_reference,
            to=[tutor.email],
        )
        if message.send(fail_silently=False) != 1:
            raise OSError("The mail provider did not accept the payment notification.")
        payout.receipt_emailed_at = timezone.now()
        payout.save(update_fields=["receipt_emailed_at", "updated_at"])
    return 1


@shared_task(ignore_result=True)
def deliver_tutor_monthly_reports():
    """Write last month's report for every tutor, then email each one once.

    Runs hourly, so a report missed while the servers were off goes out when they return.
    One address that fails does not hold up the other tutors; it is tried again next hour.
    """
    create_due_reports()
    waiting = TutorMonthlyReport.objects.filter(emailed_at__isnull=True).exclude(tutor__email="")
    sent = 0
    failure = None
    for report_id in list(waiting.order_by("month", "pk").values_list("pk", flat=True)):
        with transaction.atomic():
            report = (
                waiting.select_for_update(of=("self",), skip_locked=True)
                .select_related("tutor")
                .filter(pk=report_id)
                .first()
            )
            if report is None:
                continue
            try:
                send_report(report)
            except OSError as exc:
                failure = failure or exc
                report.last_error = type(exc).__name__
            else:
                report.emailed_to = report.tutor.email
                report.emailed_at = timezone.now()
                report.last_error = ""
                sent += 1
            report.save(update_fields=["emailed_to", "emailed_at", "last_error", "updated_at"])
    if failure is not None:
        raise failure
    return sent
