"""Record a settled off-platform EFT. This module cannot initiate a bank transfer."""

import re
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from content.models import LiveClassBooking, Payment, VideoRequest
from content.services.tutor_finance import SETTLEMENT_HOLD_DAYS
from content.tutor_finance_models import TutorContract, TutorEarning, TutorPaymentProfile, TutorPayout


def _source_delivered(earning):
    if earning.service == TutorContract.Service.COURSE:
        return (
            Payment.objects.select_for_update()
            .filter(
                reference=earning.source_reference,
                status=Payment.Status.PAID,
                gateway_verified_at__isnull=False,
                enrollment_id__isnull=False,
            )
            .exists()
        )
    if earning.service == TutorContract.Service.LIVE_CLASS:
        return (
            LiveClassBooking.objects.select_for_update()
            .filter(
                reference=earning.source_reference,
                status=LiveClassBooking.Status.COMPLETED,
                gateway_verified_at__isnull=False,
            )
            .exists()
        )
    if earning.service == TutorContract.Service.VIDEO:
        return (
            VideoRequest.objects.select_for_update()
            .filter(
                reference=earning.source_reference,
                status=VideoRequest.Status.READY,
                video_ready_at__isnull=False,
                gateway_verified_at__isnull=False,
            )
            .exclude(video_external_id="")
            .exists()
        )
    return False


@transaction.atomic
def record_settled_eft(
    *, payout_id, actor, reference, amount, last_four, confirmed_at, bank_verified, live_sale_verified
):
    if not (actor.is_active and actor.is_staff and actor.is_superuser):
        raise PermissionDenied
    if not getattr(settings, "TUTOR_MANUAL_EFT_RECORDING_ENABLED", False):
        raise PermissionDenied
    if live_sale_verified is not True:
        raise ValidationError("Confirm that the original student payment was a real settled payment, not a test.")
    if bank_verified is not True:
        raise ValidationError("Confirm that you checked the bank's settled transfer and the tutor's beneficiary.")
    normalized = reference.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{5,63}", normalized):
        raise ValidationError("Enter the bank's unique transfer reference (6 to 64 characters).")

    payout = TutorPayout.objects.select_related("earning").select_for_update().get(pk=payout_id)
    earning = payout.earning
    now = timezone.now()
    if payout.state != TutorPayout.State.AWAITING_PROVIDER or earning.state != TutorEarning.State.READY:
        raise ValidationError("Only eligible, unpaid earnings can be recorded here.")
    if amount != earning.tutor_amount or amount <= 0 or earning.currency != "ZAR":
        raise ValidationError("The settled amount must match the full ZAR amount due.")
    if (
        not earning.eligible_at
        or confirmed_at < earning.eligible_at
        or confirmed_at > now
        or confirmed_at < earning.payment_verified_at + timedelta(days=SETTLEMENT_HOLD_DAYS)
    ):
        raise ValidationError(
            "The confirmed bank settlement must be after the earnings hold and cannot be in the future."
        )
    if not _source_delivered(earning):
        raise ValidationError("The underlying student payment or service is no longer eligible.")
    profile = (
        TutorPaymentProfile.objects.select_for_update()
        .filter(tutor_id=earning.tutor_id)
        .exclude(encrypted_account_number="")
        .first()
    )
    if not profile or not re.fullmatch(r"[0-9]{4}", last_four) or last_four != profile.account_last_four:
        raise ValidationError("The bank receipt's last four digits must match the tutor's registered account.")
    try:
        with transaction.atomic():
            payout.state = TutorPayout.State.PAID
            payout.provider_name = TutorPayout.MANUAL_PROVIDER
            payout.provider_reference = normalized
            payout.bank_last_four = last_four
            payout.confirmed_at = confirmed_at
            payout.recorded_by = actor
            payout.recorded_at = now
            payout.save(
                update_fields=[
                    "state",
                    "provider_name",
                    "provider_reference",
                    "bank_last_four",
                    "confirmed_at",
                    "recorded_by",
                    "recorded_at",
                    "updated_at",
                ]
            )
    except IntegrityError:
        if TutorPayout.objects.filter(
            provider_name=TutorPayout.MANUAL_PROVIDER, provider_reference=normalized
        ).exists():
            raise ValidationError("That bank transfer reference has already been recorded.") from None
        raise
    earning.state = TutorEarning.State.PAID
    earning.save(update_fields=["state", "updated_at"])
    return payout
