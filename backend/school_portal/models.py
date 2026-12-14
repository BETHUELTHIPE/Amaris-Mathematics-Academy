import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

digits = RegexValidator(r"^[0-9]{5,16}$", "Enter the school's numeric registration identifier.")
cell = RegexValidator(r"^\+27[1-9][0-9]{8}$", "Enter a South African cell number.")


class SchoolType(models.TextChoices):
    CAPS = "CAPS", "CAPS"
    IEB = "IEB", "IEB"
    TVET = "TVET", "TVET"
    CET = "CET", "CET"


class Province(models.TextChoices):
    EASTERN_CAPE = "EC", "Eastern Cape"
    FREE_STATE = "FS", "Free State"
    GAUTENG = "GP", "Gauteng"
    KWAZULU_NATAL = "KZN", "KwaZulu-Natal"
    LIMPOPO = "LP", "Limpopo"
    MPUMALANGA = "MP", "Mpumalanga"
    NORTHERN_CAPE = "NC", "Northern Cape"
    NORTH_WEST = "NW", "North West"
    WESTERN_CAPE = "WC", "Western Cape"


class School(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=180)
    emis = models.CharField(max_length=16, unique=True, validators=[digits])
    province = models.CharField(max_length=3, choices=Province.choices)
    school_type = models.CharField(max_length=4, choices=SchoolType.choices)
    address = models.TextField(max_length=600)
    admin_name = models.CharField(max_length=160)
    admin_email = models.EmailField()
    admin_cell = models.CharField(max_length=12, validators=[cell])
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(province__in=Province.values), name="schools_valid_province"),
            models.CheckConstraint(condition=Q(school_type__in=SchoolType.values), name="schools_valid_type"),
        ]

    def __str__(self):
        return self.name


class SchoolMember(models.Model):
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    email = models.EmailField()
    verified_at = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("school", "user"), name="school_member_unique")]


class GradeLevel(models.Model):
    school_type = models.CharField(max_length=4, choices=SchoolType.choices)
    code = models.CharField(max_length=24)
    label = models.CharField(max_length=80)
    sort_order = models.PositiveSmallIntegerField()
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ("school_type", "sort_order", "code")
        constraints = [
            models.UniqueConstraint(fields=("school_type", "code"), name="grade_unique_school_type_code"),
            models.UniqueConstraint(Lower("label"), "school_type", name="grade_unique_school_type_label"),
        ]

    def __str__(self):
        return self.label


class Pricing(models.Model):
    school_type = models.CharField(max_length=4, choices=SchoolType.choices, unique=True)
    monthly_per_learner = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("450.00"))
    months = models.PositiveSmallIntegerField(default=12)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(months__gte=1, months__lte=60, monthly_per_learner__gt=0),
                name="school_pricing_positive",
            )
        ]


class UploadJob(models.Model):
    class Status(models.TextChoices):
        PROCESSING = "PROCESSING", "Processing"
        PREVIEW = "PREVIEW", "Ready to confirm"
        QUEUED = "QUEUED", "Confirmed"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="uploads")
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="school_uploads")
    on_behalf = models.BooleanField(default=False)
    original_filename = models.CharField(max_length=255)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PROCESSING)
    original_key = models.CharField(max_length=255, blank=True)
    converted_key = models.CharField(max_length=255, blank=True)
    sha256 = models.CharField(max_length=64)
    converted_sha256 = models.CharField(max_length=64, blank=True)
    total_rows = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    rejected_count = models.PositiveIntegerField(default=0)
    errors = models.JSONField(default=list, blank=True)
    consent_version = models.CharField(max_length=40)
    consent_at = models.DateTimeField()
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="confirmed_school_uploads",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=("school", "status", "-created_at"))]


class LearnerEnrollment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="enrollments")
    upload = models.ForeignKey(UploadJob, on_delete=models.PROTECT)
    grade = models.ForeignKey(GradeLevel, on_delete=models.PROTECT)
    account = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="school_enrollment"
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    date_of_birth = models.DateField()
    learner_email = models.EmailField(null=True, blank=True)
    learner_cell = models.CharField(max_length=12, blank=True, validators=[cell])
    parent_name = models.CharField(max_length=160, blank=True)
    parent_email = models.EmailField(blank=True)
    parent_cell = models.CharField(max_length=12, blank=True, validators=[cell])
    minor_on_upload = models.BooleanField()
    adult_consent_at = models.DateTimeField(null=True, blank=True)
    adult_consent_version = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("learner_email"), condition=Q(learner_email__isnull=False), name="school_learner_unique_email"
            ),
            models.UniqueConstraint(
                Lower("first_name"),
                Lower("last_name"),
                "date_of_birth",
                "school",
                name="school_learner_unique_identity",
            ),
        ]


class SchoolInvoice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="invoices")
    learner_count = models.PositiveIntegerField()
    months = models.PositiveSmallIntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    total = models.DecimalField(max_digits=15, decimal_places=2)
    currency = models.CharField(max_length=3, default="ZAR")
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    coverage_until = models.DateTimeField(null=True, blank=True)
    sponsor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sponsored_school_invoices",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(learner_count__gte=1, months__gte=1, total__gt=0, unit_price__gt=0, currency="ZAR"),
                name="school_invoice_positive_zar",
            )
        ]


class Settlement(models.Model):
    class Method(models.TextChoices):
        PAYFAST = "PAYFAST", "PayFast"
        EFT = "EFT", "Manual EFT"
        PO = "PO", "Purchase order"

    invoice = models.OneToOneField(SchoolInvoice, on_delete=models.PROTECT, related_name="settlement")
    method = models.CharField(max_length=8, choices=Method.choices)
    external_reference = models.CharField(max_length=120)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("method", "external_reference"), name="school_settlement_unique_reference")
        ]


class NotificationLog(models.Model):
    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        SENDING = "SENDING", "Sending"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    job = models.ForeignKey(UploadJob, on_delete=models.PROTECT, related_name="notifications")
    audience = models.CharField(max_length=16)
    address = models.EmailField()
    status = models.CharField(max_length=7, choices=Status.choices)
    attempted_at = models.DateTimeField(auto_now_add=True)


class SchoolInvoiceSeat(models.Model):
    """The learner cohort covered by a particular quote, frozen at issue time."""

    invoice = models.ForeignKey(SchoolInvoice, on_delete=models.PROTECT, related_name="seats")
    learner = models.ForeignKey(LearnerEnrollment, on_delete=models.PROTECT, related_name="invoice_seats")

    class Meta:
        constraints = [models.UniqueConstraint(fields=("invoice", "learner"), name="school_invoice_unique_seat")]


class LearnerSetupInvite(models.Model):
    class Delivery(models.TextChoices):
        PREPARING = "PREPARING", "Sending or uncertain"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Not sent"

    learner = models.ForeignKey(LearnerEnrollment, on_delete=models.PROTECT, related_name="setup_invites")
    token_digest = models.CharField(max_length=64, unique=True, editable=False)
    recipient_digest = models.CharField(max_length=64, editable=False)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    delivery = models.CharField(max_length=10, choices=Delivery.choices, default=Delivery.PREPARING)

    class Meta:
        indexes = [models.Index(fields=("learner", "-created_at"))]
