import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from .school_list import school_search_text
from .services.announcement_storage import announcement_files
from .services.course_media import course_files
from .student_curriculum import CURRICULUM_CHOICES, valid_scope
from .teaching import unknown_grades


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class PublishableModel(TimeStampedModel):
    is_published = models.BooleanField(default=False, db_index=True)
    publish_at = models.DateTimeField(blank=True, null=True, db_index=True)

    class Meta:
        abstract = True

    @property
    def is_live(self) -> bool:
        return self.is_published and (self.publish_at is None or self.publish_at <= timezone.now())


class SiteSettings(TimeStampedModel):
    site_name = models.CharField(max_length=120, default="Amaris Mathematics Academy")
    short_name = models.CharField(max_length=60, default="Amaris")
    managing_director = models.CharField(max_length=120, default="Bethuel Moukangwe")
    logo = models.ImageField(upload_to="branding/", blank=True)
    favicon = models.ImageField(upload_to="branding/", blank=True)
    phone = models.CharField(max_length=30, default="071 415 6665")
    email = models.EmailField(default="bethuelmoukangwe8@gmail.com")
    address = models.TextField(default="27 Tshivhase Street, Atteridgeville, Pretoria, Gauteng, 0008")
    business_hours = models.CharField(max_length=120, default="Mon–Sun, 07:00–20:00")
    website_url = models.URLField(default="https://amaris-mathematics-academy.bethuelthipe.chatgpt.site")
    footer_description = models.TextField(
        default="Structured mathematics courses for South African school, TVET and university students."
    )
    facebook_url = models.URLField(blank=True)
    instagram_url = models.URLField(blank=True)
    youtube_url = models.URLField(blank=True)
    whatsapp_number = models.CharField(max_length=30, blank=True)
    default_meta_title = models.CharField(max_length=70, blank=True)
    default_meta_description = models.CharField(max_length=170, blank=True)
    maintenance_mode = models.BooleanField(default=False)
    school_learners_per_tutor = models.PositiveSmallIntegerField(
        "learners for each tutor of a school",
        default=40,
        validators=[MinValueValidator(1)],
        help_text="With 40, a grade with 1 to 40 learners at a school gets one tutor, and 41 to 80 learners get two.",
    )

    class Meta:
        verbose_name_plural = "Site settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.site_name


class NavigationItem(TimeStampedModel):
    class Location(models.TextChoices):
        HEADER = "header", "Header"
        FOOTER = "footer", "Footer"
        BOTH = "both", "Header and footer"

    label = models.CharField(max_length=80)
    url = models.CharField(max_length=255, help_text="Internal path or full external URL")
    location = models.CharField(max_length=12, choices=Location.choices, default=Location.HEADER)
    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    open_in_new_tab = models.BooleanField(default=False)

    class Meta:
        ordering = ["location", "order", "label"]
        unique_together = [("location", "label")]
        indexes = [
            models.Index(
                fields=["location", "order"],
                condition=models.Q(is_active=True),
                name="nav_active_loc_order_idx",
            )
        ]

    def __str__(self) -> str:
        return self.label


class Page(PublishableModel):
    title = models.CharField(max_length=160)
    slug = models.SlugField(max_length=180, unique=True)
    summary = models.TextField(blank=True)
    hero_image = models.ImageField(upload_to="pages/", blank=True)
    meta_title = models.CharField(max_length=70, blank=True)
    meta_description = models.CharField(max_length=170, blank=True)
    show_in_search = models.BooleanField(default=True)
    template_key = models.CharField(max_length=60, default="standard")

    class Meta:
        ordering = ["title"]

    def __str__(self) -> str:
        return self.title


class PageSection(PublishableModel):
    page = models.ForeignKey(Page, related_name="sections", on_delete=models.CASCADE)
    section_key = models.SlugField(max_length=100)
    eyebrow = models.CharField(max_length=120, blank=True)
    heading = models.CharField(max_length=220)
    body = models.TextField(blank=True)
    image = models.ImageField(upload_to="page-sections/", blank=True)
    call_to_action_label = models.CharField(max_length=80, blank=True)
    call_to_action_url = models.CharField(max_length=255, blank=True)
    content = models.JSONField(
        default=dict,
        blank=True,
        help_text="Structured items such as statistics, cards, steps or bullet points.",
    )
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["page", "order", "id"]
        unique_together = [("page", "section_key")]
        indexes = [
            models.Index(
                fields=["page", "order"],
                condition=models.Q(is_published=True),
                name="page_section_live_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{self.page}: {self.heading}"


class CourseCategory(TimeStampedModel):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["order", "name"]
        verbose_name_plural = "Course categories"

    def __str__(self) -> str:
        return self.name


class Course(PublishableModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        REVIEW = "review", "Ready for review"
        PUBLISHED = "published", "Published"
        ARCHIVED = "archived", "Archived"

    category = models.ForeignKey(CourseCategory, related_name="courses", on_delete=models.PROTECT)
    title = models.CharField(max_length=180)
    slug = models.SlugField(max_length=200, unique=True)
    short_description = models.CharField(max_length=300)
    description = models.TextField()
    curriculum = models.CharField(max_length=100)
    academic_level = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    compare_at_price = models.DecimalField(
        max_digits=10, decimal_places=2, blank=True, null=True, validators=[MinValueValidator(0)]
    )
    cover_image = models.ImageField(upload_to="courses/covers/", storage=course_files, blank=True)
    outcomes = models.JSONField(default=list, blank=True)
    estimated_hours = models.PositiveIntegerField(default=0)
    featured = models.BooleanField(default=False, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "title"]
        indexes = [
            models.Index(
                fields=["order", "title"],
                condition=models.Q(status="published", is_published=True),
                name="course_live_order_idx",
            ),
            models.Index(
                fields=["order"],
                condition=models.Q(status="published", is_published=True, featured=True),
                name="course_featured_live_idx",
            ),
        ]

    def save(self, *args, **kwargs):
        self.is_published = self.status == self.Status.PUBLISHED
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.title


class CourseModule(TimeStampedModel):
    course = models.ForeignKey(Course, related_name="modules", on_delete=models.CASCADE)
    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    is_published = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["course", "order", "id"]
        unique_together = [("course", "order")]
        indexes = [
            models.Index(
                fields=["course", "order"],
                condition=models.Q(is_published=True),
                name="module_live_order_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{self.course}: {self.title}"


class VideoAsset(PublishableModel):
    class Provider(models.TextChoices):
        YOUTUBE = "youtube", "Private YouTube"
        S3 = "s3", "Private S3 upload"
        VIMEO = "vimeo", "Vimeo course folder"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=180)
    provider = models.CharField(max_length=12, choices=Provider.choices, default=Provider.YOUTUBE)
    youtube_video_id = models.CharField(max_length=32, blank=True)
    youtube_url = models.URLField(blank=True)
    source_file = models.FileField(upload_to="videos/%Y/%m/", blank=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="submitted_lesson_videos",
    )
    aws_media_key = models.CharField(max_length=255, blank=True, editable=False)
    vimeo_video_id = models.CharField(max_length=19, blank=True, editable=False)
    thumbnail = models.ImageField(upload_to="videos/thumbnails/", blank=True)
    captions_file = models.FileField(upload_to="videos/captions/", blank=True)
    duration_seconds = models.PositiveIntegerField(default=0)
    transcript = models.TextField(blank=True)
    allow_preview = models.BooleanField(default=False)

    class Meta:
        ordering = ["title"]

    def clean(self):
        super().clean()
        if self.provider == self.Provider.YOUTUBE:
            if not self.youtube_video_id and not self.youtube_url:
                raise ValidationError("Add a private YouTube video ID or URL.")
            if self.youtube_url and not self.youtube_video_id:
                parsed = urlparse(self.youtube_url)
                if parsed.hostname in {"youtu.be", "www.youtu.be"}:
                    self.youtube_video_id = parsed.path.strip("/")
                elif parsed.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
                    self.youtube_video_id = parse_qs(parsed.query).get("v", [""])[0]
            if not self.youtube_video_id:
                raise ValidationError("The YouTube URL does not contain a valid video ID.")
        elif self.provider == self.Provider.S3 and not (self.source_file or self.aws_media_key):
            raise ValidationError("Upload a private video file for S3-hosted videos.")
        elif self.provider == self.Provider.VIMEO and not self.vimeo_video_id:
            raise ValidationError("Upload a video to the Vimeo course folder.")

    def __str__(self) -> str:
        return self.title


class YouTubeLessonCopy(TimeStampedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        COPYING = "copying", "Copying"
        COMPLETE = "complete", "Private copy complete"
        FAILED = "failed", "Needs attention"

    video = models.OneToOneField(VideoAsset, related_name="youtube_copy", on_delete=models.CASCADE)
    channel_id = models.CharField(max_length=24)
    source_bucket = models.CharField(max_length=63)
    source_key = models.CharField(max_length=255)
    source_etag = models.CharField(max_length=128, blank=True)
    source_size = models.PositiveBigIntegerField(null=True)
    upload_session = models.URLField(max_length=2048, blank=True)
    youtube_video_id = models.CharField(max_length=11, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    lease_until = models.DateTimeField(null=True)
    issue = models.CharField(max_length=240, blank=True)

    class Meta:
        verbose_name = "YouTube lesson copy"
        verbose_name_plural = "YouTube lesson copies"


class Lesson(PublishableModel):
    module = models.ForeignKey(CourseModule, related_name="lessons", on_delete=models.CASCADE)
    title = models.CharField(max_length=180)
    slug = models.SlugField(max_length=200)
    summary = models.TextField(blank=True)
    lesson_body = models.TextField(blank=True)
    video = models.ForeignKey(VideoAsset, related_name="lessons", on_delete=models.SET_NULL, blank=True, null=True)
    duration_minutes = models.PositiveIntegerField(default=0)
    order = models.PositiveSmallIntegerField(default=0)
    is_free_preview = models.BooleanField(default=False)

    class Meta:
        ordering = ["module", "order", "id"]
        unique_together = [("module", "slug"), ("module", "order")]
        indexes = [
            models.Index(
                fields=["module", "order", "publish_at"],
                condition=models.Q(is_published=True),
                name="lesson_live_order_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{self.module}: {self.title}"


class ResourceAsset(PublishableModel):
    class ResourceType(models.TextChoices):
        WORKSHEET = "worksheet", "Worksheet"
        NOTES = "notes", "Study notes"
        PAST_PAPER = "past_paper", "Past paper"
        MEMORANDUM = "memorandum", "Memorandum"
        OTHER = "other", "Other"

    title = models.CharField(max_length=180)
    resource_type = models.CharField(max_length=20, choices=ResourceType.choices)
    file = models.FileField(upload_to="resources/%Y/%m/", storage=course_files)
    course = models.ForeignKey(Course, related_name="resources", on_delete=models.CASCADE)
    lesson = models.ForeignKey(Lesson, related_name="resources", on_delete=models.CASCADE, blank=True, null=True)
    description = models.TextField(blank=True)
    student_download_allowed = models.BooleanField(default=True)

    class Meta:
        ordering = ["course", "title"]

    def __str__(self) -> str:
        return self.title


class PricingPlan(PublishableModel):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    billing_label = models.CharField(max_length=80, blank=True)
    features = models.JSONField(default=list, blank=True)
    call_to_action_label = models.CharField(max_length=80, default="Register first")
    call_to_action_url = models.CharField(max_length=255, default="/register")
    featured = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "price"]

    def __str__(self) -> str:
        return self.name


class Testimonial(PublishableModel):
    student_name = models.CharField(max_length=120)
    student_context = models.CharField(max_length=160, blank=True)
    quote = models.TextField()
    photo = models.ImageField(upload_to="testimonials/", blank=True)
    rating = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1)])
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "student_name"]

    def clean(self):
        super().clean()
        if self.rating > 5:
            raise ValidationError("Rating cannot be higher than 5.")

    def __str__(self) -> str:
        return self.student_name


class FAQ(PublishableModel):
    question = models.CharField(max_length=240)
    answer = models.TextField()
    category = models.CharField(max_length=100, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "question"]
        verbose_name = "FAQ"
        verbose_name_plural = "FAQs"

    def __str__(self) -> str:
        return self.question


class Announcement(PublishableModel):
    title = models.CharField(max_length=180)
    message = models.TextField()
    link_label = models.CharField(max_length=80, blank=True)
    link_url = models.CharField(max_length=255, blank=True)
    expires_at = models.DateTimeField(blank=True, null=True)
    priority = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["-priority", "-created_at"]
        indexes = [
            models.Index(
                fields=["-priority", "-created_at", "expires_at"],
                condition=models.Q(is_published=True),
                name="announcement_live_idx",
            )
        ]

    def __str__(self) -> str:
        return self.title


class AnnouncementMedia(TimeStampedModel):
    """Superuser-managed marketing attachments stored in the CMS S3 bucket."""

    class Kind(models.TextChoices):
        IMAGE = "image", "Image"
        VIDEO = "video", "Video"
        PDF = "pdf", "PDF"

    announcement = models.ForeignKey(Announcement, related_name="media", on_delete=models.CASCADE)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    title = models.CharField(max_length=180)
    file = models.FileField(upload_to="marketing/announcements/%Y/%m/", storage=announcement_files)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ("order", "id")
        verbose_name_plural = "announcement media"

    def clean(self):
        super().clean()
        if not self.file:
            raise ValidationError({"file": "Upload a marketing file."})
        from pathlib import Path

        extensions: dict[str, set[str]] = {
            self.Kind.IMAGE: {".jpg", ".jpeg", ".png", ".webp"},
            self.Kind.VIDEO: {".mp4", ".webm"},
            self.Kind.PDF: {".pdf"},
        }
        extension = Path(self.file.name).suffix.lower()
        if extension not in extensions.get(self.kind, set()):
            raise ValidationError({"file": "File extension does not match the selected media type."})
        # Existing stored objects should not trigger a remote S3 HEAD during metadata edits.
        if not self.file._committed:
            if self.file.size > 1024**3:
                raise ValidationError({"file": "Maximum announcement file size is 1 GB."})
            # Validate signatures to reject renamed HTML or executable files.
            pos = self.file.tell()
            header = self.file.read(16)
            self.file.seek(pos)
            valid = {
                ".pdf": header.startswith(b"%PDF-"),
                ".png": header.startswith(b"\x89PNG\r\n\x1a\n"),
                ".jpg": header.startswith(b"\xff\xd8\xff"),
                ".jpeg": header.startswith(b"\xff\xd8\xff"),
                ".webp": header[:4] == b"RIFF" and header[8:12] == b"WEBP",
                ".mp4": header[4:8] == b"ftyp",
                ".webm": header.startswith(b"\x1a\x45\xdf\xa3"),
            }
            if not valid.get(extension, False):
                raise ValidationError({"file": "File content does not match the allowed format."})

    def __str__(self):
        return self.title


class ContactEnquiry(TimeStampedModel):
    class Status(models.TextChoices):
        NEW = "new", "New"
        IN_PROGRESS = "in_progress", "In progress"
        RESOLVED = "resolved", "Resolved"
        SPAM = "spam", "Spam"

    class AIReply(models.TextChoices):
        NOT_QUEUED = "not_queued", "Not queued"
        PENDING = "pending", "Waiting to be sent"
        ANSWERED = "answered", "Answered by Amaris AI"
        RECEIPT = "receipt", "Receipt only, needs a person"
        FAILED = "failed", "Not sent, needs a person"

    name = models.CharField(max_length=120)
    email = models.EmailField(unique=False)
    phone = models.CharField(max_length=30, blank=True)
    country = models.CharField(max_length=2, blank=True, default="")
    province = models.CharField(max_length=160, blank=True, default="")
    city = models.CharField(max_length=160, blank=True, default="")
    subject = models.CharField(max_length=180)
    message = models.TextField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NEW, db_index=True)
    assigned_to = models.ForeignKey(
        "auth.User", related_name="assigned_enquiries", on_delete=models.SET_NULL, blank=True, null=True
    )
    admin_notes = models.TextField(blank=True)
    resolved_at = models.DateTimeField(blank=True, null=True)
    # Database defaults keep earlier enquiries, and any saved by the previous release, out of the queue.
    ai_reply_status = models.CharField(
        "Amaris AI reply",
        max_length=16,
        choices=AIReply.choices,
        default=AIReply.NOT_QUEUED,
        db_default=AIReply.NOT_QUEUED,
    )
    ai_reply_text = models.TextField("Reply written by Amaris AI", blank=True, default="", db_default="")
    ai_reply_attempts = models.PositiveSmallIntegerField(default=0, db_default=0)
    ai_reply_next_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "Contact enquiries"
        indexes = [
            models.Index(fields=["status", "-created_at"], name="enquiry_status_created_idx"),
            models.Index(fields=["ai_reply_status", "ai_reply_next_at"], name="enquiry_ai_reply_due_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.subject} — {self.name}"


def register_number(prefix, joined_at, pk):
    """STU-2026-00042: unique because the database never gives two rows, or a deleted one, the same id."""
    return f"{prefix}-{timezone.localtime(joined_at).year}-{pk:05d}"


class School(models.Model):
    """A school or TVET college of South Africa, from the official list. See content/school_list.py."""

    code = models.CharField("EMIS number", max_length=40, unique=True, help_text="A college has a short name instead.")
    name = models.CharField(max_length=160)
    province = models.CharField(max_length=40, db_index=True)
    district = models.CharField(max_length=120, blank=True)
    town = models.CharField(max_length=120, blank=True)
    sector = models.CharField(
        max_length=16, choices=(("public", "Public"), ("independent", "Independent"), ("tvet", "TVET college"))
    )
    is_active = models.BooleanField("shown to students", default=True)
    # The words that a search looks through, in small letters and without accents.
    search_text = models.CharField(max_length=460, editable=False)

    class Meta:
        ordering = ("name", "pk")
        verbose_name = "school or college"
        verbose_name_plural = "schools and colleges"

    def save(self, *args, **kwargs):
        self.search_text = school_search_text(self.name, self.town, self.district)
        super().save(*args, **kwargs)

    @property
    def place(self) -> str:
        return ", ".join(filter(None, (self.town, self.province)))

    def __str__(self) -> str:
        return f"{self.name} ({self.place})"


class StudentRecord(TimeStampedModel):
    student_number = models.CharField(max_length=20, unique=True, null=True, editable=False)
    supabase_user_id = models.UUIDField(unique=True, db_index=True)
    email = models.EmailField(unique=True)
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80)
    mobile = models.CharField(max_length=30, blank=True)
    institution = models.CharField(max_length=160, blank=True)
    # Set when the student picked their school from the list. The name above then follows it.
    school = models.ForeignKey(School, on_delete=models.SET_NULL, related_name="students", blank=True, null=True)
    curriculum = models.CharField(max_length=16, choices=CURRICULUM_CHOICES, blank=True, default="", db_default="")
    academic_level = models.CharField(max_length=100, blank=True)
    grade_year = models.PositiveSmallIntegerField(
        "grade is for the year", blank=True, null=True, help_text="In a later year the website asks for the new grade."
    )
    is_active = models.BooleanField(default=True)
    # Empty until the student has answered. A learner under 18 must give a parent's address.
    is_adult = models.BooleanField("18 or older", blank=True, null=True)
    # A school teacher who trains with us, and not someone who works for the academy or follows learners for a school.
    is_teacher = models.BooleanField(
        "school teacher in training",
        default=False,
        db_default=False,
        help_text="Uses everything a student uses, and may change the grade or level at any time.",
    )
    # Only for a school teacher: what they teach, in words, with commas. See teaching.py.
    teaching_grades = models.CharField(
        "teaches grades",
        max_length=300,
        blank=True,
        default="",
        db_default="",
        help_text="CAPS Grade 10, NC(V) Level 2",
    )
    teaching_subjects = models.CharField("teaches subjects", max_length=400, blank=True, default="", db_default="")

    class Meta:
        ordering = ["last_name", "first_name"]
        verbose_name_plural = "registered students"

    def save(self, *args, **kwargs):
        adding = self._state.adding
        super().save(*args, **kwargs)
        if adding:
            self.assign_number()

    def assign_number(self):
        """Give this student their number once. It never changes afterwards."""
        if not self.student_number:
            prefix = "TCH" if self.is_teacher else "STU"
            self.student_number = register_number(prefix, self.created_at, self.pk)
            type(self).objects.filter(pk=self.pk).update(student_number=self.student_number)

    def clean(self):
        super().clean()
        if self.curriculum and not valid_scope(self.curriculum, self.academic_level):
            raise ValidationError({"academic_level": "Select a level for this curriculum."})
        if unknown := unknown_grades(self.teaching_grades):
            raise ValidationError({"teaching_grades": f"Not a grade we know: {', '.join(unknown)}"})

    def __str__(self) -> str:
        name = f"{self.first_name} {self.last_name} ({self.email})"
        return f"{name}, school teacher" if self.is_teacher else name


class SchoolTeacher(StudentRecord):
    """The register of school teachers in training. The same records, listed apart from the learners."""

    class Meta:
        proxy = True
        verbose_name = "school teacher"
        verbose_name_plural = "school teachers in training"


class StudentPastGrade(models.Model):
    """A grade the student was in before. Courses paid for in it stay open."""

    student = models.ForeignKey(StudentRecord, on_delete=models.CASCADE, related_name="past_grades")
    curriculum = models.CharField(max_length=16, choices=CURRICULUM_CHOICES)
    academic_level = models.CharField(max_length=100)
    school_year = models.PositiveSmallIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")

    def __str__(self) -> str:
        return f"{self.get_curriculum_display()} {self.academic_level}"


class TutorTeachingScope(TimeStampedModel):
    """A Library grant assigned by an administrator, not tutor-supplied profile data."""

    tutor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="approved_teaching_scopes"
    )
    curriculum = models.CharField(max_length=16, choices=CURRICULUM_CHOICES)
    level = models.CharField(max_length=100)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ("tutor", "curriculum", "level")
        constraints = [
            models.UniqueConstraint(fields=("tutor", "curriculum", "level"), name="unique_tutor_teaching_scope"),
        ]

    def clean(self):
        super().clean()
        if not valid_scope(self.curriculum, self.level):
            raise ValidationError({"level": "Select a valid grade or level for this curriculum."})
        if (
            self.active
            and self.tutor_id
            and not (self.tutor.is_active and self.tutor.groups.filter(name="Tutors").exists())
        ):
            raise ValidationError({"tutor": "Choose an active member of the Tutors group."})

    def __str__(self):
        return f"{self.tutor} • {self.get_curriculum_display()} • {self.level}"


# Tutor-selected sessions may run for whole hours up to one day.
LIVE_CLASS_MAX_HOURS = 24


def live_class_hold_expiry():
    return timezone.now() + timedelta(minutes=30)


def holding_booking_q(now, prefix=""):
    """Bookings that keep a tutor's time: confirmed classes, plus requests and checkouts still in time."""
    return models.Q(**{f"{prefix}status": "confirmed"}) | models.Q(
        **{f"{prefix}status__in": ("requested", "pending_payment"), f"{prefix}hold_expires_at__gt": now}
    )


def video_request_payment_expiry():
    return timezone.now() + timedelta(hours=24)


class TutorAvailabilitySlot(TimeStampedModel):
    class Programme(models.TextChoices):
        CAPS = "caps", "CAPS"
        IEB = "ieb", "IEB"
        TVET = "tvet", "TVET"
        UNIVERSITY = "university", "University"

    class Subject(models.TextChoices):
        MATHEMATICS = "mathematics", "Mathematics"
        MATHEMATICAL_LITERACY = "mathematical_literacy", "Mathematical Literacy"

    tutor = models.ForeignKey(
        "auth.User",
        related_name="live_class_slots",
        on_delete=models.PROTECT,
    )
    programme = models.CharField(max_length=20, choices=Programme.choices, db_index=True)
    subject = models.CharField(max_length=32, choices=Subject.choices, db_index=True)
    level = models.CharField(max_length=80, db_index=True)
    starts_at = models.DateTimeField(db_index=True)
    ends_at = models.DateTimeField()
    zoom_join_url = models.URLField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    requested = models.BooleanField(
        default=False,
        db_default=False,
        editable=False,
        help_text="Created by a student's booking request, never offered to other students.",
    )

    class Meta:
        ordering = ["starts_at", "tutor__first_name", "tutor__last_name"]
        constraints = [
            # Requests for a time that was declined or lapsed may be made again, so their
            # rows are guarded by the overlap check under the tutor lock instead.
            models.UniqueConstraint(
                fields=("tutor", "starts_at"),
                condition=models.Q(requested=False),
                name="liveclass_tutor_start_unique",
            )
        ]
        indexes = [
            models.Index(
                fields=("programme", "subject", "level", "starts_at"),
                name="liveclass_slot_lookup_idx",
            )
        ]

    @property
    def duration_hours(self) -> int:
        if not self.starts_at or not self.ends_at:
            return 0
        duration = self.ends_at - self.starts_at
        if (
            duration <= timedelta(0)
            or duration > timedelta(hours=LIVE_CLASS_MAX_HOURS)
            or duration % timedelta(hours=1) != timedelta(0)
        ):
            return 0
        return duration // timedelta(hours=1)

    def clean(self):
        super().clean()
        if not self.starts_at or not self.ends_at:
            return
        if not self.duration_hours:
            raise ValidationError(f"Live class slots must last 1 to {LIVE_CLASS_MAX_HOURS} whole hours.")
        if self.is_active and not self.zoom_join_url:
            raise ValidationError("An active live-class slot must have a Zoom join URL.")
        if self.is_active and self.tutor_id:
            overlapping = TutorAvailabilitySlot.objects.filter(
                models.Q(is_active=True, requested=False)
                | models.Q(
                    pk__in=LiveClassBooking.objects.filter(
                        holding_booking_q(timezone.now()), slot__tutor_id=self.tutor_id, slot__requested=True
                    ).values("slot_id")
                ),
                tutor_id=self.tutor_id,
                starts_at__lt=self.ends_at,
                ends_at__gt=self.starts_at,
            )
            if self.pk:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError("This tutor has another active session that overlaps these hours.")

    @property
    def tutor_display_name(self) -> str:
        full_name = self.tutor.get_full_name().strip()
        return full_name or self.tutor.get_username()

    def __str__(self) -> str:
        return f"{self.tutor_display_name} — {timezone.localtime(self.starts_at):%Y-%m-%d %H:%M}"


class LiveClassBooking(TimeStampedModel):
    class PaymentProvider(models.TextChoices):
        PAYFAST = "payfast", "PayFast"

    class Status(models.TextChoices):
        REQUESTED = "requested", "Waiting for tutor"
        DECLINED = "declined", "Declined by tutor"
        PENDING_PAYMENT = "pending_payment", "Pending payment"
        CONFIRMED = "confirmed", "Confirmed"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"
        COMPLETED = "completed", "Completed"
        PAYMENT_REVIEW = "payment_review", "Paid booking requiring review"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference = models.CharField(max_length=100, unique=True)
    idempotency_key = models.CharField(max_length=64, unique=True, editable=False)
    student = models.ForeignKey(StudentRecord, related_name="live_class_bookings", on_delete=models.PROTECT)
    slot = models.ForeignKey(TutorAvailabilitySlot, related_name="bookings", on_delete=models.PROTECT)
    programme = models.CharField(max_length=20, choices=TutorAvailabilitySlot.Programme.choices)
    subject = models.CharField(max_length=32, choices=TutorAvailabilitySlot.Subject.choices)
    level = models.CharField(max_length=80)
    topic = models.CharField(max_length=180)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default="250.00")
    currency = models.CharField(max_length=3, default="ZAR")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
        db_index=True,
    )
    hold_expires_at = models.DateTimeField(default=live_class_hold_expiry, db_index=True)
    payment_provider = models.CharField(
        max_length=12, choices=PaymentProvider.choices, default=PaymentProvider.PAYFAST, db_default="payfast"
    )
    provider_reference = models.CharField(max_length=160, blank=True)
    paid_at = models.DateTimeField(blank=True, null=True)
    gateway_verified_at = models.DateTimeField(blank=True, null=True)
    invoice_number = models.CharField(max_length=120, blank=True, null=True, unique=True)
    confirmation_sent_at = models.DateTimeField(blank=True, null=True)
    tutor_confirmation_sent_at = models.DateTimeField(blank=True, null=True)
    admin_confirmation_sent_at = models.DateTimeField(blank=True, null=True)
    reminder_sent_at = models.DateTimeField(blank=True, null=True)
    # The link the student was last emailed. When the class link differs, they are sent the new one.
    zoom_link_sent = models.URLField(blank=True, default="", db_default="", editable=False)
    # Only used when the student asked for the time instead of choosing a published slot.
    tutor_answered_at = models.DateTimeField(blank=True, null=True)
    decline_reason = models.CharField(max_length=500, blank=True, default="", db_default="")
    request_sent_at = models.DateTimeField(blank=True, null=True)
    answer_sent_at = models.DateTimeField(blank=True, null=True)
    # A class is recorded only when the student, or a parent for a minor, agreed while booking.
    recording_agreed_at = models.DateTimeField(blank=True, null=True)
    recording_reminders = models.PositiveSmallIntegerField(default=0, db_default=0, editable=False)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=("slot",),
                condition=models.Q(status__in=("requested", "pending_payment", "confirmed")),
                name="liveclass_active_slot_unique",
            ),
        ]
        indexes = [
            models.Index(fields=("student", "status", "-created_at"), name="liveclass_student_status_idx"),
            models.Index(fields=("status", "hold_expires_at"), name="liveclass_hold_status_idx"),
        ]

    def __str__(self) -> str:
        return self.reference


class LiveClassRecording(TimeStampedModel):
    """One uploaded video of a live class. A class whose recording was stopped and restarted has several."""

    booking = models.ForeignKey(LiveClassBooking, related_name="recordings", on_delete=models.PROTECT)
    s3_key = models.CharField("S3 file", max_length=255, unique=True)
    size_bytes = models.PositiveBigIntegerField()
    saved_at = models.DateTimeField("saved to S3 at", blank=True, null=True, db_index=True)
    hidden_at = models.DateTimeField(
        "removed by the tutor at",
        blank=True,
        null=True,
        help_text="The tutor said this is the wrong video. Only super admins can still watch it.",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "class recording"

    def __str__(self) -> str:
        return f"{self.booking} video {self.pk}"


class BookingAdminEmail(TimeStampedModel):
    """One email to the super admin about a tutor booking, kept as it was written at the time."""

    class Event(models.TextChoices):
        BOOKED = "booked", "Tutor booked"
        ACCEPTED = "accepted", "Accepted by tutor"
        DECLINED = "declined", "Declined by tutor"
        UNANSWERED = "unanswered", "Tutor did not answer"

    booking = models.ForeignKey(LiveClassBooking, related_name="admin_emails", on_delete=models.PROTECT)
    event = models.CharField(max_length=12, choices=Event.choices, db_index=True)
    subject = models.CharField(max_length=255)
    body = models.TextField()
    recipients = models.TextField(blank=True)
    sent_at = models.DateTimeField(blank=True, null=True, db_index=True)
    s3_key = models.CharField("S3 file", max_length=255, blank=True)
    s3_saved_at = models.DateTimeField("saved to S3 at", blank=True, null=True)
    last_error = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "booking email"
        constraints = [models.UniqueConstraint(fields=("booking", "event"), name="booking_admin_email_event_unique")]

    def __str__(self) -> str:
        return self.subject


class VideoRequest(TimeStampedModel):
    class RequestType(models.TextChoices):
        CHAPTER_TOPIC = "chapter_topic", "Chapter or topic video"
        PREVIOUS_ASSIGNMENT = "previous_assignment", "Previous assignment walkthrough"
        PREVIOUS_EXAM = "previous_exam", "Previous exam walkthrough"
        COMPLETE_CONTENT = "complete_content", "Complete subject content"

    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "Pending payment"
        QUEUED = "queued", "Paid and queued"
        TUTOR_ASSIGNED = "tutor_assigned", "Tutor assigned"
        RECORDING = "recording", "Recording"
        PROCESSING = "processing", "Processing"
        REVIEW = "review", "Quality review"
        READY = "ready", "Ready"
        CANCELLED = "cancelled", "Cancelled"
        PAYMENT_REVIEW = "payment_review", "Payment requiring review"

    class VideoProvider(models.TextChoices):
        YOUTUBE = "youtube", "YouTube unlisted"
        DIRECT = "direct", "Private direct video"
        VIMEO = "vimeo", "Vimeo"
        S3 = "s3", "Private AWS S3"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference = models.CharField(max_length=100, unique=True)
    idempotency_key = models.CharField(max_length=64, unique=True, editable=False)
    student = models.ForeignKey(StudentRecord, related_name="video_requests", on_delete=models.PROTECT)
    assigned_tutor = models.ForeignKey(
        "auth.User",
        related_name="assigned_video_requests",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    programme = models.CharField(max_length=20, choices=TutorAvailabilitySlot.Programme.choices)
    subject = models.CharField(max_length=32, choices=TutorAvailabilitySlot.Subject.choices)
    level = models.CharField(max_length=80)
    topic = models.CharField(max_length=180)
    request_type = models.CharField(max_length=24, choices=RequestType.choices)
    instructions = models.TextField(blank=True)
    explanation_style = models.CharField(max_length=120, blank=True)
    preferred_duration_minutes = models.PositiveSmallIntegerField(default=60)
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    currency = models.CharField(max_length=3, default="ZAR")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
        db_index=True,
    )
    payment_expires_at = models.DateTimeField(default=video_request_payment_expiry, db_index=True)
    provider_reference = models.CharField(max_length=160, blank=True)
    paid_at = models.DateTimeField(blank=True, null=True)
    gateway_verified_at = models.DateTimeField(blank=True, null=True)
    queue_entered_at = models.DateTimeField(blank=True, null=True, db_index=True)
    priority_paid_at = models.DateTimeField(blank=True, null=True, db_index=True)
    ticket_number = models.CharField(max_length=120, blank=True, null=True, unique=True)
    invoice_number = models.CharField(max_length=120, blank=True, null=True, unique=True)
    video_provider = models.CharField(
        max_length=12,
        choices=VideoProvider.choices,
        default=VideoProvider.YOUTUBE,
    )
    video_external_id = models.CharField(
        max_length=160,
        blank=True,
        help_text="Store only the provider ID or private object key, never a public URL.",
    )
    uploaded_video = models.ForeignKey(
        VideoAsset,
        related_name="video_requests",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        help_text=(
            "The finished video, uploaded under Video assets to Vimeo or private AWS S3. "
            "Leave that video unpublished if only this student should see it. "
            "Choosing it here fills in the two fields below."
        ),
    )
    video_ready_at = models.DateTimeField(blank=True, null=True)
    confirmation_sent_at = models.DateTimeField(blank=True, null=True)
    position_one_sent_at = models.DateTimeField(blank=True, null=True)
    recording_sent_at = models.DateTimeField(blank=True, null=True)
    ready_notification_sent_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=("student", "status", "-created_at"), name="video_req_student_idx"),
            models.Index(fields=("status", "queue_entered_at"), name="video_req_queue_idx"),
            models.Index(fields=("status", "payment_expires_at"), name="video_req_expiry_idx"),
        ]

    def clean(self):
        super().clean()
        if not 15 <= self.preferred_duration_minutes <= 180:
            raise ValidationError("Preferred video duration must be between 15 and 180 minutes.")
        self._use_uploaded_video()
        fulfilment_statuses = {
            self.Status.QUEUED,
            self.Status.TUTOR_ASSIGNED,
            self.Status.RECORDING,
            self.Status.PROCESSING,
            self.Status.REVIEW,
            self.Status.READY,
        }
        if self.status in fulfilment_statuses and (self.gateway_verified_at is None or not self.ticket_number):
            raise ValidationError("Only server-verified paid requests may enter fulfilment.")
        if self.status == self.Status.READY and not self.video_external_id:
            raise ValidationError("A ready video request must have a private video reference.")
        if self.video_provider == self.VideoProvider.YOUTUBE and self.video_external_id:
            parsed = urlparse(self.video_external_id)
            if parsed.scheme or parsed.netloc:
                raise ValidationError("Store the YouTube video ID, not a YouTube URL.")

    def _use_uploaded_video(self):
        uploads = (self.VideoProvider.VIMEO, self.VideoProvider.S3)
        if self.uploaded_video is None:
            if self.video_provider in uploads:
                raise ValidationError({"uploaded_video": "Choose the video uploaded to Vimeo or AWS S3."})
            return
        video = self.uploaded_video
        references: dict[str, str] = {
            VideoAsset.Provider.VIMEO: video.vimeo_video_id,
            VideoAsset.Provider.S3: video.aws_media_key,
        }
        reference = references.get(video.provider)
        if not reference:
            raise ValidationError({"uploaded_video": "Choose a video uploaded to Vimeo or AWS S3."})
        self.video_provider = video.provider
        self.video_external_id = reference

    @property
    def tutor_display_name(self) -> str:
        if self.assigned_tutor is None:
            return "Tutor assignment pending"
        return self.assigned_tutor.get_full_name().strip() or self.assigned_tutor.get_username()

    def __str__(self) -> str:
        return self.ticket_number or self.reference


class VideoRequestDocument(TimeStampedModel):
    request = models.ForeignKey(VideoRequest, related_name="documents", on_delete=models.CASCADE)
    original_name = models.CharField(max_length=255)
    storage_path = models.CharField(max_length=512, unique=True, editable=False)
    content_type = models.CharField(max_length=100)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64, editable=False)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=("request", "created_at"), name="video_req_doc_idx")]

    def __str__(self) -> str:
        return self.original_name


class Enrollment(TimeStampedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending payment"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    student = models.ForeignKey(StudentRecord, related_name="enrollments", on_delete=models.PROTECT)
    course = models.ForeignKey(Course, related_name="enrollments", on_delete=models.PROTECT)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    progress_percent = models.PositiveSmallIntegerField(default=0)
    last_lesson = models.ForeignKey(
        Lesson,
        related_name="last_resumed_enrollments",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    last_position_seconds = models.PositiveIntegerField(default=0)
    progress_updated_at = models.DateTimeField(blank=True, null=True)
    enrolled_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["-enrolled_at"]
        unique_together = [("student", "course")]
        indexes = [models.Index(fields=["student", "status", "-enrolled_at"], name="enrol_student_status_idx")]

    def clean(self):
        super().clean()
        if self.progress_percent > 100:
            raise ValidationError("Progress cannot be higher than 100%.")
        last_lesson = self.last_lesson
        if last_lesson is not None and last_lesson.module.course_id != self.course_id:
            raise ValidationError("The resume lesson must belong to the enrollment course.")

    def __str__(self) -> str:
        return f"{self.student} — {self.course}"


class Payment(TimeStampedModel):
    class Provider(models.TextChoices):
        PAYFAST = "payfast", "PayFast"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        REFUNDED = "refunded", "Refunded"

    reference = models.CharField(max_length=100, unique=True)
    student = models.ForeignKey(StudentRecord, related_name="payments", on_delete=models.PROTECT)
    course = models.ForeignKey(Course, related_name="payments", on_delete=models.PROTECT)
    enrollment = models.ForeignKey(
        Enrollment, related_name="payments", on_delete=models.SET_NULL, blank=True, null=True
    )
    provider = models.CharField(max_length=16, choices=Provider.choices)
    provider_reference = models.CharField(max_length=160, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    currency = models.CharField(max_length=3, default="ZAR")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    paid_at = models.DateTimeField(blank=True, null=True)
    gateway_verified_at = models.DateTimeField(
        blank=True,
        null=True,
        db_index=True,
        help_text="Set only after server-side gateway verification succeeds.",
    )
    verification_source = models.CharField(
        max_length=40,
        blank=True,
        editable=False,
        help_text="Opaque verification method identifier; never store credentials here.",
    )
    raw_response = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["created_at"],
                condition=models.Q(status="paid", gateway_verified_at__isnull=False, enrollment__isnull=True),
                name="payment_reconcile_idx",
            ),
            models.Index(fields=["student", "status", "-created_at"], name="payment_student_status_idx"),
        ]

    def __str__(self) -> str:
        return self.reference


class PaymentReconciliationRun(TimeStampedModel):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING, db_index=True)
    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    payments_scanned = models.PositiveIntegerField(default=0)
    enrollments_repaired = models.PositiveIntegerField(default=0)
    unresolved_count = models.PositiveIntegerField(default=0)
    error_code = models.CharField(
        max_length=120,
        blank=True,
        editable=False,
        help_text="Non-sensitive exception class or operational code only.",
    )

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["status", "-started_at"], name="reconcile_status_time_idx")]

    def __str__(self) -> str:
        return f"{timezone.localtime(self.started_at):%Y-%m-%d %H:%M} — {self.status}"


class WebVitalBucket(models.Model):
    """Coarse daily counts only; never store visitors, URLs, IPs or raw events."""

    day = models.DateField()
    release = models.CharField(max_length=12, default="unknown")
    metric = models.CharField(max_length=3)
    route = models.CharField(max_length=24)
    device = models.CharField(max_length=8)
    network = models.CharField(max_length=8)
    bucket = models.PositiveSmallIntegerField()
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["day", "release", "metric", "route", "device", "network", "bucket"],
                name="rum_daily_bucket_unique",
            )
        ]
        indexes = [models.Index(fields=["-day", "metric"], name="rum_day_metric_idx")]
        verbose_name = "Anonymous daily Web Vital bucket"
        verbose_name_plural = "Anonymous daily Web Vital buckets"

    def __str__(self) -> str:
        return f"{self.day} {self.release} {self.metric} {self.route} {self.device}/{self.network}: {self.count}"


# Django discovers the recruitment models through this application module.
from .direct_upload_models import DirectUpload  # noqa: E402,F401
from .library_models import LibraryResource  # noqa: E402,F401
from .math_activity_review import MathActivityReview  # noqa: E402,F401
from .math_correction_notification_models import MathCorrectionReadyNotice  # noqa: E402,F401
from .math_guardian_models import MathTutorGuardianAuthorization  # noqa: E402,F401
from .math_lesson_watch_models import MathLessonWatch  # noqa: E402,F401
from .math_tutor_presence_models import MathTutorPresence  # noqa: E402,F401
from .parent_report_models import ParentContact, ProgressReport, StudentActivity  # noqa: E402,F401
from .school_account_models import SchoolAccount, SchoolLearner, SchoolStaff  # noqa: E402,F401
from .student_page_models import StudentPageView  # noqa: E402,F401
from .tutor_application_models import TutorApplication, TutorApplicationDocument  # noqa: E402,F401
from .tutor_personnel_models import TutorPersonnelRecord  # noqa: E402,F401
from .tutor_record_models import TutorRecord  # noqa: E402,F401
