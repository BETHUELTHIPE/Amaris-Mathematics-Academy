import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

identifier_validator = RegexValidator(r"^[0-9A-Za-z_-]{3,48}$", "Enter a recognized institution identifier.")
cell = RegexValidator(r"^\+27[1-9][0-9]{8}$", "Enter a South African cell number.")


class ExamBody(models.TextChoices):
    CAPS = "CAPS", "CAPS/NSC"
    IEB = "IEB", "IEB"
    NCV = "NCV", "NCV"
    CET = "CET", "CET"


class Sector(models.TextChoices):
    PUBLIC = "PUBLIC", "Public school"
    INDEPENDENT = "INDEPENDENT", "Independent school"
    TVET = "TVET", "TVET college"
    CET = "CET", "CET college"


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


class Institution(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=180)
    identifier = models.CharField(max_length=48, unique=True, validators=[identifier_validator])
    reported_identifier = models.CharField(max_length=40, blank=True, db_default="")
    province = models.CharField(max_length=3, choices=Province.choices)
    exam_body = models.CharField(max_length=4, choices=ExamBody.choices)
    sector = models.CharField(max_length=11, choices=Sector.choices, default=Sector.PUBLIC)
    town = models.CharField(max_length=150, blank=True)
    directory_entry = models.OneToOneField("DirectoryEntry", null=True, blank=True, on_delete=models.PROTECT)
    primary_claimant = models.OneToOneField(
        "SchoolMember", null=True, blank=True, on_delete=models.PROTECT, related_name="owned_institution"
    )
    exam_body_verified_at = models.DateTimeField(null=True, blank=True)
    needs_exam_review = models.BooleanField(default=False)
    address = models.TextField(max_length=600)
    admin_name = models.CharField(max_length=160)
    admin_email = models.EmailField()
    admin_cell = models.CharField(max_length=12, validators=[cell])
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(province__in=Province.values), name="schools_valid_province"),
            models.CheckConstraint(condition=Q(exam_body__in=ExamBody.values), name="institutions_valid_exam"),
            models.CheckConstraint(condition=Q(sector__in=Sector.values), name="institutions_valid_sector"),
        ]

    def __str__(self):
        return self.name


class SchoolMember(models.Model):
    school = models.ForeignKey(Institution, on_delete=models.PROTECT, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    email = models.EmailField()
    requested_exam_body = models.CharField(max_length=4, choices=ExamBody.choices, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("school", "user"), name="school_member_unique")]


class GradeLevel(models.Model):
    exam_body = models.CharField(max_length=4, choices=ExamBody.choices)
    code = models.CharField(max_length=24)
    label = models.CharField(max_length=80)
    sort_order = models.PositiveSmallIntegerField()
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ("exam_body", "sort_order", "code")
        constraints = [
            models.UniqueConstraint(fields=("exam_body", "code"), name="grade_unique_exam_body_code"),
            models.UniqueConstraint(Lower("label"), "exam_body", name="grade_unique_exam_body_label"),
        ]

    def __str__(self):
        return self.label


class Pricing(models.Model):
    exam_body = models.CharField(max_length=4, choices=ExamBody.choices, unique=True)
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
    school = models.ForeignKey(Institution, on_delete=models.PROTECT, related_name="uploads")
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
    school = models.ForeignKey(Institution, on_delete=models.PROTECT, related_name="enrollments")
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
    school = models.ForeignKey(Institution, on_delete=models.PROTECT, related_name="invoices")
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
    smtp_accepted_at = models.DateTimeField(null=True, blank=True, editable=False)
    consumed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    delivery = models.CharField(max_length=10, choices=Delivery.choices, default=Delivery.PREPARING)

    class Meta:
        indexes = [models.Index(fields=("learner", "-created_at"))]


class LearnerSetupAdminNotice(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Queued"
        SENDING = "SENDING", "Sending or outcome uncertain"
        SENT = "SENT", "Accepted by mail server"
        FAILED = "FAILED", "Not sent"
        CANCELLED = "CANCELLED", "Recipient no longer authorized"

    invite = models.ForeignKey(LearnerSetupInvite, on_delete=models.PROTECT, related_name="admin_notices")
    admin = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    recipient_email = models.EmailField(editable=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    smtp_accepted_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("invite", "admin"), name="setup_notice_once_per_admin")]
        indexes = [models.Index(fields=("status", "created_at"), name="school_setup_notice_ready")]


class DirectoryEntry(models.Model):
    class Kind(models.TextChoices):
        SCHOOL = "SCHOOL", "School"
        COLLEGE = "COLLEGE", "College"
        CAMPUS = "CAMPUS", "Campus"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=24)
    source_key = models.CharField(max_length=96)
    official_identifier = models.CharField(max_length=48, blank=True)
    name = models.CharField(max_length=220)
    town = models.CharField(max_length=150, blank=True)
    suburb = models.CharField(max_length=150, blank=True)
    province = models.CharField(max_length=3, choices=Province.choices)
    sector = models.CharField(max_length=11, choices=Sector.choices)
    exam_body = models.CharField(max_length=4, choices=ExamBody.choices, blank=True)
    exam_source = models.CharField(max_length=12, blank=True)
    phase = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=40)
    kind = models.CharField(max_length=7, choices=Kind.choices)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="campuses")
    claimable = models.BooleanField(default=False)
    present = models.BooleanField(default=True)
    source_url = models.URLField(max_length=600)
    source_period = models.CharField(max_length=24)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("source", "source_key"), name="institution_directory_source_key"),
            models.CheckConstraint(
                condition=Q(kind="CAMPUS", parent__isnull=False) | (~Q(kind="CAMPUS") & Q(parent__isnull=True)),
                name="directory_campus_requires_parent",
            ),
        ]
        indexes = [models.Index(fields=("source", "present"))]

    def __str__(self):
        return self.name


class ActivityEvent(models.Model):
    class Role(models.TextChoices):
        STUDENT = "STUDENT", "Student"
        TUTOR = "TUTOR", "Tutor"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    learner = models.ForeignKey(LearnerEnrollment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    role = models.CharField(max_length=8, choices=Role.choices)
    event_type = models.CharField(max_length=32)
    object_type = models.CharField(max_length=16, blank=True)
    object_ref = models.CharField(max_length=40, blank=True)
    occurred_at = models.DateTimeField(default=timezone.now, editable=False)
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    result = models.CharField(max_length=16, blank=True)
    students_affected = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ("-occurred_at", "-pk")
        indexes = [
            models.Index(fields=("role", "occurred_at"), name="school_act_role_date"),
            models.Index(fields=("user", "occurred_at"), name="school_act_user_date"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(role__in=("STUDENT", "TUTOR")), name="school_act_role_valid"),
            models.CheckConstraint(
                condition=Q(score__isnull=True) | Q(score__gte=0, score__lte=100), name="school_act_score_percent"
            ),
        ]


class SchoolArtifactDownload(models.Model):
    class Kind(models.TextChoices):
        UPLOAD = "UPLOAD", "Original learner upload"
        REPORT = "REPORT", "Activity report"

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    object_ref = models.CharField(max_length=40)
    storage_key = models.CharField(max_length=255)
    issued_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-issued_at", "-pk")
        indexes = [models.Index(fields=("kind", "issued_at"), name="school_download_kind_date")]


class SectorPricing(models.Model):
    sector = models.CharField(max_length=11, choices=Sector.choices, unique=True)
    monthly_per_learner = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("450.00"))
    months = models.PositiveSmallIntegerField(default=12)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(months__gte=1, months__lte=60, monthly_per_learner__gt=0),
                name="school_sector_pricing_positive",
            )
        ]

    def __str__(self):
        return self.get_sector_display()


# Register separately maintained report models under the school_portal app label.
from . import tutor_ops_models  # noqa: E402,F401
from .reports_models import ReportNotificationLog, ReportRun, TutorReportContact  # noqa: E402,F401


class SchoolCourseGrant(models.Model):
    """Courses explicitly included in a paid school seat, independent of retail enrolments."""

    course = models.OneToOneField("content.Course", on_delete=models.CASCADE, related_name="school_grant")
    enabled = models.BooleanField(default=False, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.course.title


from . import student_ops_models  # noqa: E402,F401
