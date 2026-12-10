"""Sandbox-only subscriptions; verified settlement is the sole entitlement source."""

import calendar
import hashlib
import os
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import IntegrityError, transaction
from django.db.models import Exists, Q
from django.utils import timezone

from content.models import Course, Enrollment, StudentRecord
from content.services.invoice_document import InvoiceDocument, InvoiceLine, render_document
from content.services.payments import (
    PAYFAST_SANDBOX_URL,
    NotificationResult,
    PaymentSecurityError,
    _payfast_credentials,
    _payfast_mode,
    generate_payfast_signature,
)
from content.subscription_models import CurriculumSubscription, IncludedSessionRequest

PRICES = {4: Decimal("3800.00"), 8: Decimal("7600.00")}
CURRICULUM_ALIASES = {
    "caps": {"CAPS"},
    "ieb": {"IEB"},
    "nated": {"NATED", "TVET NATED"},
    "ncv": {"NCV", "NC(V)", "TVET NC(V)"},
    "university": {"Higher Education", "University", "UNISA", "University / UNISA"},
}


def add_calendar_months(value, months):
    offset = value.year * 12 + value.month - 1 + months
    year, month = divmod(offset, 12)
    month += 1
    return value.replace(year=year, month=month, day=min(value.day, calendar.monthrange(year, month)[1]))


def live_subscriptions(student, now=None):
    now = now or timezone.now()
    return CurriculumSubscription.objects.filter(
        student=student,
        status=CurriculumSubscription.Status.PAID,
        gateway_verified_at__isnull=False,
        gateway_mode="sandbox",
        starts_at__lte=now,
        ends_at__gt=now,
    )


def curriculum_filter(labels, prefix=""):
    query = Q(pk__isnull=True)
    for label in labels:
        query |= Q(**{prefix + "curriculum__iexact": label})
    return query


def active_course_access(student, course_slug=None):
    """Reuse progress rows, while only a live paid subscription can authorize access."""
    invalid = Q(pk__isnull=True)
    if _payfast_mode() != "sandbox":
        return invalid
    now = timezone.now()
    live = live_subscriptions(student, now)
    keys = set(live.values_list("curriculum", flat=True))
    if not keys:
        return invalid
    labels = {label for key in keys for label in CURRICULUM_ALIASES.get(key, ())}
    courses = Course.objects.filter(
        curriculum_filter(labels), is_published=True, status=Course.Status.PUBLISHED
    ).filter(Q(publish_at__isnull=True) | Q(publish_at__lte=now))
    if course_slug:
        courses = courses.filter(slug=course_slug)
    courses = courses.exclude(enrollments__student=student)
    # Preserve prior progress, any existing independent purchase, and cancellations.
    Enrollment.objects.bulk_create(
        [Enrollment(student=student, course_id=pk, status=Enrollment.Status.ACTIVE)
         for pk in courses.values_list("pk", flat=True)],
        ignore_conflicts=True,
    )
    entitlement = invalid
    for key in keys:
        if key not in CURRICULUM_ALIASES:
            continue
        entitlement |= (
            curriculum_filter(CURRICULUM_ALIASES[key], "course__")
            & Q(Exists(live.filter(curriculum=key)))
        )
    return (
        entitlement
        & Q(course__is_published=True, course__status=Course.Status.PUBLISHED)
        & (Q(course__publish_at__isnull=True) | Q(course__publish_at__lte=now))
    )


def sandbox_origin(value):
    url = urlsplit(value)
    if (
        url.scheme != "https" or not url.hostname or url.username or url.password or
        url.query or url.fragment or url.path not in ("", "/")
    ):
        raise PaymentSecurityError("Secure sandbox checkout URLs are not configured.")
    return value.rstrip("/")


def create_subscription_checkout(*, student, curriculum, months, idempotency_key):
    if not getattr(settings, "COURSE_SUBSCRIPTIONS_SANDBOX_ENABLED", False) or _payfast_mode() != "sandbox":
        raise PaymentSecurityError("Subscription checkout is not available in this environment.")
    if curriculum not in CURRICULUM_ALIASES or months not in PRICES:
        raise PaymentSecurityError("Choose a curriculum and a four- or eight-month plan.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", idempotency_key) or not student.is_active:
        raise PaymentSecurityError("Invalid subscription checkout.")
    site = sandbox_origin(settings.PUBLIC_SITE_URL)
    api = sandbox_origin(os.getenv("PUBLIC_API_URL", "") or site)
    merchant, key, passphrase = _payfast_credentials()
    with transaction.atomic():
        StudentRecord.objects.select_for_update().get(pk=student.pk)
        reference = "SUB-" + hashlib.sha256(f"{student.pk}:{idempotency_key}".encode()).hexdigest()[:32].upper()
        item = CurriculumSubscription.objects.filter(reference=reference).first()
        if item and (item.curriculum != curriculum or item.months != months):
            raise PaymentSecurityError("Checkout key belongs to another subscription.")
        if not item:
            if live_subscriptions(student).filter(curriculum=curriculum).exists():
                raise PaymentSecurityError("You already have an active subscription for this curriculum.")
            item = CurriculumSubscription.objects.filter(
                student=student, curriculum=curriculum, gateway_mode="sandbox", status=CurriculumSubscription.Status.PENDING
            ).first()
            if item and item.months != months:
                raise PaymentSecurityError("A different term for this curriculum is already awaiting payment.")
            if not item:
                item = CurriculumSubscription.objects.create(
                    student=student, reference=reference, idempotency_key=idempotency_key, curriculum=curriculum,
                    months=months, amount=PRICES[months], gateway_mode="sandbox",
                )
    if item.status != item.Status.PENDING or item.gateway_mode != "sandbox":
        raise PaymentSecurityError("This order is already settled; view your subscriptions.")
    fields = {
        "merchant_id": merchant,
        "merchant_key": key,
        "return_url": f"{site}/subscriptions/status?reference={item.reference}",
        "cancel_url": f"{site}/subscriptions/status?reference={item.reference}&cancelled=1",
        "notify_url": f"{api}/api/v1/payfast/itn/",
        "name_first": student.first_name[:100],
        "name_last": student.last_name[:100],
        "email_address": student.email[:100],
        "m_payment_id": item.reference,
        "amount": f"{item.amount:.2f}",
        "item_name": f"{item.get_curriculum_display()} course subscription - {months} months"[:100],
        "custom_str1": str(student.supabase_user_id),
        "custom_str2": f"{curriculum}:{months}",
    }
    fields = {name: value for name, value in fields.items() if value}
    fields["signature"] = generate_payfast_signature(fields, passphrase)
    return item, PAYFAST_SANDBOX_URL, fields


def process_subscription_notification(payload, *, gateway):
    if _payfast_mode() != "sandbox":
        return NotificationResult(False, "pending", reason="Subscription settlement is not enabled in this mode.")
    reference = str(payload.get("m_payment_id", ""))
    item = CurriculumSubscription.objects.select_related("student").filter(reference=reference).first()
    if item is None:
        return NotificationResult(False, "pending", reason="Unknown subscription.")
    try:
        merchant, _, _ = _payfast_credentials()
        amount = Decimal(str(payload.get("amount_gross", "")))
        valid = (
            amount.is_finite() and amount == item.amount and item.currency == "ZAR" and item.gateway_mode == "sandbox"
            and str(payload.get("merchant_id", "")) == merchant
            and str(payload.get("custom_str1", "")) == str(item.student.supabase_user_id)
            and str(payload.get("custom_str2", "")) == f"{item.curriculum}:{item.months}"
            and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,160}", str(payload.get("pf_payment_id", ""))))
        )
        if not valid or not gateway.verify_notification(payload):
            return NotificationResult(False, "pending", reason="Subscription verification failed.")
    except (InvalidOperation, ValueError):
        return NotificationResult(False, "pending", reason="Invalid subscription payment.")
    except (OSError, TimeoutError):
        return NotificationResult(False, "pending", reason="Payment verification unavailable.", retryable=True)

    try:
        with transaction.atomic():
            student = StudentRecord.objects.select_for_update().get(pk=item.student_id)
            item = CurriculumSubscription.objects.select_for_update().get(pk=item.pk)
            provider = str(payload["pf_payment_id"])
            if item.provider_reference and item.provider_reference != provider:
                return NotificationResult(False, item.status, reason="Payment reference conflict.")
            if CurriculumSubscription.objects.filter(provider_reference=provider).exclude(pk=item.pk).exists():
                return NotificationResult(False, item.status, reason="Payment reference already used.")
            state, now = str(payload.get("payment_status", "")).upper(), timezone.now()
            if item.status == item.Status.REFUNDED:
                return NotificationResult(True, item.status, duplicate=True)
            if state in {"REFUNDED", "REVERSED"}:
                item.status = item.Status.REFUNDED
            elif state != "COMPLETE":
                return NotificationResult(True, item.status)
            elif item.status != item.Status.PENDING:
                return NotificationResult(True, item.status, duplicate=True)
            elif not student.is_active or live_subscriptions(student, now).filter(curriculum=item.curriculum).exists():
                item.status = item.Status.REVIEW
            else:
                item.status = item.Status.PAID
                item.starts_at = now
                item.ends_at = add_calendar_months(now.astimezone(ZoneInfo("Africa/Johannesburg")), item.months)
            item.provider_reference = provider
            item.gateway_verified_at = item.gateway_verified_at or now
            item.save(update_fields=["status", "starts_at", "ends_at", "provider_reference", "gateway_verified_at", "updated_at"])
    except IntegrityError:
        return NotificationResult(False, "pending", reason="Payment reference conflict.")
    return NotificationResult(True, item.status)


@transaction.atomic
def request_included_session(subscription, preferred_start):
    StudentRecord.objects.select_for_update().get(pk=subscription.student_id)
    subscription = CurriculumSubscription.objects.select_for_update().get(pk=subscription.pk)
    now = timezone.now()
    if _payfast_mode() != "sandbox" or not live_subscriptions(subscription.student, now).filter(pk=subscription.pk).exists():
        raise PaymentSecurityError("An active verified subscription is required.")
    previous = subscription.session_requests.filter(preferred_start=preferred_start).first()
    if previous:
        return previous, False
    period = timedelta(hours=2)
    if not (now < preferred_start < now + timedelta(days=35) and
            subscription.starts_at <= preferred_start and preferred_start + period <= subscription.ends_at):
        raise PaymentSecurityError("Choose a future two-hour session within your active term and next 35 days.")
    local = preferred_start.astimezone(ZoneInfo("Africa/Johannesburg"))
    week = local.date() - timedelta(days=local.weekday())
    if (local + period).date() >= week + timedelta(days=7):
        raise PaymentSecurityError("The requested session must fit inside one South African calendar week.")
    if IncludedSessionRequest.objects.filter(
        subscription__student=subscription.student,
        preferred_start__gt=preferred_start - period,
        preferred_start__lt=preferred_start + period,
    ).exists():
        raise PaymentSecurityError("You already requested an overlapping included session.")
    slots = set(subscription.session_requests.filter(week_start=week).values_list("ordinal", flat=True))
    ordinal = next((n for n in (1, 2) if n not in slots), None)
    if ordinal is None:
        raise PaymentSecurityError("Two included sessions have already been requested for that week.")
    return IncludedSessionRequest.objects.create(
        subscription=subscription, preferred_start=preferred_start, week_start=week, ordinal=ordinal
    ), True


@transaction.atomic
def subscription_invoice(item):
    item = CurriculumSubscription.objects.select_for_update().select_related("student").get(pk=item.pk)
    if item.status != item.Status.PAID or item.gateway_verified_at is None or item.gateway_mode != "sandbox":
        raise PaymentSecurityError("A verified subscription payment is required.")
    storage = storages["student_private"]
    key = item.pdf_storage_path
    if not key:
        number = f"INV-{item.reference}"
        data = render_document(
            InvoiceDocument(
                number=number,
                issue_date=timezone.localtime(item.gateway_verified_at).strftime("%d %B %Y"),
                student_name=f"{item.student.first_name} {item.student.last_name}".strip(),
                student_email=item.student.email,
                reference=item.provider_reference or item.reference,
                currency="ZAR",
                lines=(
                    InvoiceLine(
                        description=f"{item.months}-month {item.get_curriculum_display()} course subscription",
                        details=(
                            f"Access: {item.starts_at:%d %B %Y} to {item.ends_at:%d %B %Y}",
                            "Includes 2 x 2-hour one-to-one Zoom sessions per week (4 hours total)",
                            "Published courses in the selected curriculum",
                            "One upfront payment",
                        ),
                        quantity=Decimal("1"),
                        unit_price=item.amount,
                    ),
                ),
                total=item.amount,
            )
        )
        key = storage.save(f"{item.student.supabase_user_id}/subscriptions/{number}.pdf", ContentFile(data))
        item.pdf_storage_path = key
        item.save(update_fields=["pdf_storage_path", "updated_at"])
    return storage.open(key, "rb")
