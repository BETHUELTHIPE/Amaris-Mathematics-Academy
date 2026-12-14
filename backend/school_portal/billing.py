import calendar
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Institution, Pricing, SchoolInvoice, SchoolInvoiceSeat, SectorPricing, Settlement


def _add_months(value, months):
    year, month = divmod(value.year * 12 + value.month - 1 + months, 12)
    month += 1
    return value.replace(year=year, month=month, day=min(value.day, calendar.monthrange(year, month)[1]))


@transaction.atomic
def issue_invoice(school):
    school = Institution.objects.select_for_update().get(pk=school.pk)
    if not school.approved_at or not school.exam_body_verified_at:
        raise ValidationError("The school is not approved.")
    try:
        if settings.SCHOOLS_SECTOR_PRICING_ENABLED:
            price = SectorPricing.objects.select_for_update().get(sector=school.sector, active=True)
        else:
            price = Pricing.objects.select_for_update().get(exam_body=school.exam_body, active=True)
    except (Pricing.DoesNotExist, SectorPricing.DoesNotExist) as exc:
        raise ValidationError("Pricing is not configured for this school type.") from exc
    cohort = set(school.enrollments.values_list("pk", flat=True))
    count = len(cohort)
    if count == 0:
        raise ValidationError("An invoice requires at least one confirmed learner.")
    total = price.monthly_per_learner * price.months * count
    prior = school.invoices.filter(
        paid_at__isnull=True,
        learner_count=count,
        months=price.months,
        unit_price=price.monthly_per_learner,
        total=total,
    ).first()
    if prior and set(prior.seats.values_list("learner_id", flat=True)) == cohort:
        return prior
    invoice = SchoolInvoice.objects.create(
        school=school, learner_count=count, months=price.months, unit_price=price.monthly_per_learner, total=total
    )
    SchoolInvoiceSeat.objects.bulk_create(
        [SchoolInvoiceSeat(invoice=invoice, learner_id=learner_id) for learner_id in cohort], batch_size=500
    )
    return invoice


def current_paid_seat(learner):
    now = timezone.now()
    return learner.invoice_seats.filter(
        invoice__school_id=learner.school_id,
        invoice__paid_at__lte=now,
        invoice__coverage_until__gt=now,
        invoice__settlement__isnull=False,
    ).exists()


@transaction.atomic
def _record(*, invoice_id, amount, method, reference, actor=None):
    invoice = SchoolInvoice.objects.select_for_update().get(pk=invoice_id)
    if (
        not isinstance(reference, str)
        or not reference.strip()
        or len(reference) > 120
        or not amount.is_finite()
        or amount != invoice.total
    ):
        raise ValidationError("The payment does not match the invoice.")
    reference = reference.strip()
    prior = Settlement.objects.filter(invoice=invoice).first()
    if prior:
        if (prior.method, prior.external_reference) == (method, reference):
            return invoice
        raise ValidationError("This invoice already has a recorded settlement.")
    try:
        with transaction.atomic():
            Settlement.objects.create(invoice=invoice, method=method, external_reference=reference, recorded_by=actor)
    except IntegrityError as exc:
        raise ValidationError("That payment reference was already used.") from exc
    now = timezone.now()
    invoice.paid_at, invoice.coverage_until = now, _add_months(now, invoice.months)
    invoice.save(update_fields=("paid_at", "coverage_until"))
    return invoice


def record_manual(*, invoice_id, amount, method, reference, actor):
    if not actor.is_active or not actor.is_staff or not actor.has_perm("school_portal.add_settlement"):
        raise PermissionDenied
    if method not in {Settlement.Method.EFT, Settlement.Method.PO}:
        raise ValidationError("Not a manual payment method.")
    return _record(invoice_id=invoice_id, amount=amount, method=method, reference=reference, actor=actor)


def record_payfast(*, payload, verify):
    # The verifier is server-owned; a checkout-return URL or caller flag cannot settle an invoice.
    if not verify(payload) or payload.get("payment_status") != "COMPLETE":
        raise ValidationError("Unverified or incomplete PayFast notification.")
    if payload.get("custom_str1") != "amaris-school-v1":
        raise ValidationError("Wrong checkout type.")
    try:
        amount = Decimal(payload["amount_gross"])
    except (KeyError, InvalidOperation, TypeError) as exc:
        raise ValidationError("Invalid payment amount.") from exc
    return _record(
        invoice_id=payload.get("m_payment_id"),
        amount=amount,
        method=Settlement.Method.PAYFAST,
        reference=payload.get("pf_payment_id"),
    )


def paid_school_summary(invoice):
    # This projection is the only data supplied to the sponsor receipt.
    return {
        "school_name": invoice.school.name,
        "learner_count": invoice.learner_count,
        "payment_received": bool(invoice.paid_at),
        "invoice_reference": str(invoice.pk),
        "currency": invoice.currency,
        "total": invoice.total,
        "paid_at": invoice.paid_at,
    }
