from django.conf import settings
from django.db import models
from django.utils import timezone

from .models import Course, Enrollment, Payment, StudentRecord, TimeStampedModel


class PaymentWebhookEvent(TimeStampedModel):
    class State(models.TextChoices):
        RECEIVED = "received", "Received"
        RETRYABLE = "retryable", "Retryable"
        PROCESSED = "processed", "Processed"
        REJECTED = "rejected", "Rejected"

    provider = models.CharField(max_length=16, default=Payment.Provider.PAYFAST)
    provider_reference = models.CharField(max_length=160)
    payment_status = models.CharField(max_length=32)
    local_reference = models.CharField(max_length=100)
    payment = models.ForeignKey(
        Payment,
        related_name="webhook_events",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
    )
    payload_hash = models.CharField(max_length=64, blank=True, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.RECEIVED, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error_code = models.CharField(max_length=80, blank=True, editable=False)
    verified_at = models.DateTimeField(blank=True, null=True)
    processed_at = models.DateTimeField(blank=True, null=True)
    # When the super admins were emailed that this payment needs a person to look at it.
    alerted_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=("provider", "provider_reference", "payment_status"),
                name="pay_webhook_provider_status_unique",
            )
        ]
        indexes = [
            models.Index(fields=("state", "-created_at"), name="pay_webhook_state_time_idx"),
            models.Index(fields=("local_reference",), name="pay_webhook_local_ref_idx"),
        ]

    def __str__(self) -> str:
        # An order can have several payments; the refund page must show which one did not pay for it.
        unused = " — did not pay for the order" if self.last_error_code else ""
        return f"{self.local_reference} — PayFast {self.provider_reference} — {self.payment_status}{unused}"


class Invoice(TimeStampedModel):
    payment = models.OneToOneField(Payment, related_name="invoice", on_delete=models.PROTECT)
    invoice_number = models.CharField(max_length=120, unique=True)
    student = models.ForeignKey(StudentRecord, related_name="invoices", on_delete=models.PROTECT)
    course = models.ForeignKey(Course, related_name="invoices", on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default="ZAR")
    issued_at = models.DateTimeField()
    pdf_storage_path = models.CharField(max_length=512, blank=True, editable=False)
    pdf_sha256 = models.CharField(max_length=64, blank=True, editable=False)
    pdf_generated_at = models.DateTimeField(blank=True, null=True, editable=False)
    pdf_last_error_code = models.CharField(max_length=120, blank=True, editable=False)

    class Meta:
        ordering = ["-issued_at"]

    def __str__(self) -> str:
        return self.invoice_number


class ServiceTicket(TimeStampedModel):
    class Status(models.TextChoices):
        FULFILLED = "fulfilled", "Fulfilled"

    payment = models.OneToOneField(Payment, related_name="service_ticket", on_delete=models.PROTECT)
    enrollment = models.ForeignKey(Enrollment, related_name="service_tickets", on_delete=models.PROTECT)
    ticket_number = models.CharField(max_length=120, unique=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.FULFILLED, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.ticket_number


class NotificationOutbox(TimeStampedModel):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    payment = models.OneToOneField(Payment, related_name="success_notification", on_delete=models.PROTECT)
    event_type = models.CharField(max_length=40, default="payment_success")
    destination = models.EmailField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED, db_index=True)
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name = "payment email"
        verbose_name_plural = "payment emails"
        indexes = [models.Index(fields=("status", "created_at"), name="notify_outbox_status_idx")]

    def __str__(self) -> str:
        return f"{self.event_type} — {self.payment.reference}"


class StudentAlert(TimeStampedModel):
    """One message about an order or registration, sent by email once and, for an order, shown to the student.

    It is saved together with the change it reports, so no step passes without telling the student.
    """

    # Empty for messages that go by email only: those to a tutor, and student and tutor numbers.
    student = models.ForeignKey(StudentRecord, related_name="alerts", on_delete=models.PROTECT, blank=True, null=True)
    key = models.CharField(max_length=300, unique=True, editable=False)
    category = models.CharField(
        max_length=16,
        choices=(
            ("payment", "Course"),
            ("live_class", "Live class"),
            ("video_request", "Video request"),
            ("registration", "Registration"),
        ),
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    details = models.JSONField(default=list, blank=True)
    href = models.CharField("page", max_length=300, blank=True)
    recipient = models.EmailField()
    sent_at = models.DateTimeField("emailed at", blank=True, null=True, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return self.title


class Refund(TimeStampedModel):
    """Money already returned by hand in PayFast. Recording it here never moves money."""

    event = models.OneToOneField(
        PaymentWebhookEvent, related_name="refund", on_delete=models.PROTECT, verbose_name="PayFast payment"
    )
    student = models.ForeignKey(StudentRecord, related_name="refunds", on_delete=models.PROTECT, editable=False)
    order_reference = models.CharField(max_length=100, db_index=True, editable=False)
    amount = models.DecimalField("amount refunded", max_digits=10, decimal_places=2)
    refunded_on = models.DateField("refunded in PayFast on", default=timezone.localdate)
    closes_order = models.BooleanField(
        "close the order",
        default=True,
        help_text=(
            "The course closes, or the class or video is cancelled, and the tutor does not earn from it. "
            "Untick this to refund part of the price and keep the order. "
            "A second payment for the same order never closes it."
        ),
    )
    note = models.CharField("private note", max_length=300, blank=True, help_text="The student does not see this.")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", on_delete=models.PROTECT, blank=True, null=True, editable=False
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"R{self.amount} for {self.order_reference}"
