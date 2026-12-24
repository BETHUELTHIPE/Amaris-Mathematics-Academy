from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.cache import caches
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.defaultfilters import filesizeformat
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from kombu.exceptions import OperationalError

from .admin_invoices import ArchivedInvoiceAdminMixin
from .admin_media import VideoAssetForm, begin_admin_upload
from .course_admin import (
    CourseForm,
    CourseModuleForm,
    CourseModuleInline,
    CoursePartForm,
    CourseResourceInline,
    LessonForm,
    LessonInline,
    LessonResourceInline,
)
from .course_upload import CourseUploadAdminMixin
from .direct_upload_admin import COURSE_RESOURCE_WIDGETS, DirectUploadInputMixin
from .models import (
    FAQ,
    LIVE_CLASS_MAX_HOURS,
    Announcement,
    AnnouncementMedia,
    BookingAdminEmail,
    ContactEnquiry,
    Course,
    CourseCategory,
    CourseModule,
    Enrollment,
    Lesson,
    LiveClassBooking,
    LiveClassRecording,
    NavigationItem,
    Page,
    PageSection,
    Payment,
    PaymentReconciliationRun,
    PricingPlan,
    ResourceAsset,
    SiteSettings,
    StudentRecord,
    Testimonial,
    TutorAvailabilitySlot,
    TutorTeachingScope,
    VideoAsset,
    VideoRequest,
    VideoRequestDocument,
    WebVitalBucket,
    YouTubeLessonCopy,
)
from .services import paystack
from .services.announcement_storage import readable, upload_ready
from .services.live_class_recordings import saved_recordings, watch_url
from .services.live_classes import process_paystack_live_class_payment
from .services.payments import PaymentSecurityError
from .services.youtube_copy import eligible_source, youtube_copy_enabled
from .services.zoom_links import zoom_link_problem
from .student_curriculum import course_enrolment_open
from .tasks import upload_private_youtube_copy

admin.site.site_header = "Amaris Mathematics Academy"
admin.site.site_title = "Amaris Academy Admin"
admin.site.index_title = "Content and learning operations"


class TimeStampedAdmin(admin.ModelAdmin):
    readonly_fields = ("created_at", "updated_at")
    list_per_page = 30
    save_on_top = True


class PublishableAdmin(TimeStampedAdmin):
    list_filter = ("is_published", "publish_at")
    actions = ("publish_selected", "unpublish_selected")

    def _update_publishing(self, queryset, **fields):
        updated = queryset.update(updated_at=timezone.now(), **fields)
        if updated:
            transaction.on_commit(caches["public_content"].clear, using=queryset.db)
        return updated

    @admin.action(permissions=("change",), description="Publish selected items now")
    def publish_selected(self, request, queryset):
        updated = self._update_publishing(queryset, is_published=True, publish_at=timezone.now())
        self.message_user(request, f"Published {updated} item(s).", messages.SUCCESS)

    @admin.action(permissions=("change",), description="Unpublish selected items")
    def unpublish_selected(self, request, queryset):
        updated = self._update_publishing(queryset, is_published=False, publish_at=None)
        self.message_user(request, f"Unpublished {updated} item(s).", messages.SUCCESS)


@admin.register(SiteSettings)
class SiteSettingsAdmin(TimeStampedAdmin):
    fieldsets = (
        ("Brand", {"fields": ("site_name", "short_name", "managing_director", "logo", "favicon")}),
        ("Contact", {"fields": ("phone", "email", "address", "business_hours", "website_url", "whatsapp_number")}),
        (
            "Website",
            {"fields": ("footer_description", "default_meta_title", "default_meta_description", "maintenance_mode")},
        ),
        ("Social media", {"fields": ("facebook_url", "instagram_url", "youtube_url")}),
        ("Audit", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not SiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(NavigationItem)
class NavigationItemAdmin(TimeStampedAdmin):
    list_display = ("label", "url", "location", "order", "is_active")
    list_editable = ("order", "is_active")
    list_filter = ("location", "is_active")
    search_fields = ("label", "url")


class PageSectionInline(admin.StackedInline):
    model = PageSection
    extra = 0
    fields = (
        "section_key",
        "eyebrow",
        "heading",
        "body",
        "image",
        "call_to_action_label",
        "call_to_action_url",
        "content",
        "order",
        "is_published",
        "publish_at",
    )
    ordering = ("order",)


@admin.register(Page)
class PageAdmin(PublishableAdmin):
    list_display = ("title", "slug", "template_key", "is_published", "publish_at", "updated_at")
    list_filter = PublishableAdmin.list_filter + ("template_key", "show_in_search")
    search_fields = ("title", "slug", "summary", "meta_title")
    prepopulated_fields = {"slug": ("title",)}
    inlines = (PageSectionInline,)


@admin.register(PageSection)
class PageSectionAdmin(PublishableAdmin):
    list_display = ("heading", "page", "section_key", "order", "is_published", "updated_at")
    list_filter = PublishableAdmin.list_filter + ("page",)
    list_editable = ("order", "is_published")
    search_fields = ("heading", "eyebrow", "body", "section_key")
    autocomplete_fields = ("page",)


@admin.register(CourseCategory)
class CourseCategoryAdmin(TimeStampedAdmin):
    list_display = ("name", "slug", "order", "is_active", "updated_at")
    list_editable = ("order", "is_active")
    search_fields = ("name", "description")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Course)
class CourseAdmin(CourseUploadAdminMixin, PublishableAdmin):
    form = CourseForm
    list_display = (
        "title",
        "category",
        "curriculum",
        "academic_level",
        "price",
        "status",
        "featured",
        "updated_at",
    )
    list_filter = ("status", "featured", "category", "curriculum", "academic_level")
    list_editable = ("status", "featured")
    search_fields = ("title", "slug", "short_description", "description", "curriculum")
    prepopulated_fields = {"slug": ("title",)}
    autocomplete_fields = ("category",)
    inlines = (CourseModuleInline, CourseResourceInline)
    fieldsets = (
        ("Course", {"fields": ("category", "title", "slug", "short_description", "description")}),
        ("Academic details", {"fields": ("curriculum", "academic_level", "outcomes", "estimated_hours")}),
        ("Price and artwork", {"fields": ("price", "compare_at_price", "cover_image")}),
        ("Publishing", {"fields": ("status", "featured", "order", "publish_at")}),
        ("Audit", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.status == Course.Status.PUBLISHED:
            self._warn_if_nobody_can_enrol(request, [obj])
        if "title" not in form.fields:  # Quick edits in the list already show each status.
            return
        if obj.status != Course.Status.PUBLISHED:
            notice = f"“{obj}” is not on the website. Set its status to Published to show it."
        elif not obj.is_live:
            notice = f"“{obj}” will appear on the website once its publish date has passed."
        else:
            return
        self.message_user(request, notice, messages.WARNING)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if form.instance.status == Course.Status.PUBLISHED:  # Its modules are saved by now.
            self._warn_if_empty(request, [form.instance])

    def _warn_if_empty(self, request, courses):
        """Students open a course at a lesson, so one without lessons can be bought but not opened."""
        ready = set(
            Lesson.objects.filter(
                Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now()),
                is_published=True,
                module__is_published=True,
                module__course__in=courses,
            ).values_list("module__course_id", flat=True)
        )
        titles = [course.title for course in courses if course.pk not in ready]
        if titles:
            more = f" and {len(titles) - 5} more" if len(titles) > 5 else ""
            self.message_user(
                request,
                f"Students who buy these courses have no published lesson to open yet: {', '.join(titles[:5])}{more}. "
                "Open the course, add a module under Course modules, save, then choose Add lessons.",
                messages.WARNING,
            )

    def _warn_if_nobody_can_enrol(self, request, courses):
        titles = [c.title for c in courses if not course_enrolment_open(c.curriculum, c.academic_level)]
        if titles:
            self.message_user(
                request,
                f"Visitors can see these courses, but no student can enrol: {', '.join(titles)}. "
                "Use a curriculum and academic level that students register with, such as CAPS and Grade 12, "
                "or NC(V) and NCV Level 2.",
                messages.WARNING,
            )

    @admin.action(permissions=("change",), description="Publish selected courses now")
    def publish_selected(self, request, queryset):
        courses = list(queryset)  # The list filters may no longer match once these are published.
        updated = self._update_publishing(
            queryset,
            status=Course.Status.PUBLISHED,
            is_published=True,
            publish_at=timezone.now(),
        )
        self.message_user(request, f"Published {updated} course(s).", messages.SUCCESS)
        self._warn_if_nobody_can_enrol(request, courses)
        self._warn_if_empty(request, courses)

    @admin.action(permissions=("change",), description="Return selected courses to draft")
    def unpublish_selected(self, request, queryset):
        updated = self._update_publishing(queryset, status=Course.Status.DRAFT, is_published=False, publish_at=None)
        self.message_user(request, f"Moved {updated} course(s) to draft.", messages.SUCCESS)


@admin.register(CourseModule)
class CourseModuleAdmin(TimeStampedAdmin):
    list_display = ("title", "course", "order", "is_published", "updated_at")
    list_filter = ("is_published", "course")
    list_editable = ("order", "is_published")
    search_fields = ("title", "description", "course__title")
    autocomplete_fields = ("course",)
    form = CourseModuleForm
    inlines = (LessonInline,)
    change_form_template = "admin/content/course_part_form.html"


@admin.register(Lesson)
class LessonAdmin(PublishableAdmin):
    list_display = ("title", "module", "order", "duration_minutes", "is_free_preview", "is_published")
    list_filter = PublishableAdmin.list_filter + ("is_free_preview", "module__course")
    list_editable = ("order", "is_free_preview", "is_published")
    search_fields = ("title", "summary", "lesson_body", "module__title", "module__course__title")
    prepopulated_fields = {"slug": ("title",)}
    autocomplete_fields = ("module", "video")
    form = LessonForm
    inlines = (LessonResourceInline,)
    fieldsets = (
        ("Lesson", {"fields": ("module", "title", "summary", "lesson_body", "video", "duration_minutes")}),
        ("Publishing", {"fields": ("is_published", "publish_at", "is_free_preview", "order", "slug")}),
        ("Audit", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )
    change_form_template = "admin/content/course_part_form.html"


@admin.register(VideoAsset)
class VideoAssetAdmin(PublishableAdmin):
    form = VideoAssetForm
    list_display = ("title", "provider", "submitted_by", "is_published", "created_at")
    list_filter = ("provider",) + PublishableAdmin.list_filter
    search_fields = ("title",)
    actions = PublishableAdmin.actions + ("copy_to_private_youtube",)

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not request.user.is_superuser or not youtube_copy_enabled():
            actions.pop("copy_to_private_youtube", None)
        return actions

    @admin.action(description="Copy one published S3 lesson to private YouTube")
    def copy_to_private_youtube(self, request, queryset):
        if not request.user.is_superuser or not youtube_copy_enabled():
            return
        assets = list(queryset[:2])
        if len(assets) != 1 or not eligible_source(assets[0]):
            self.message_user(
                request, "Select one published lesson video stored in the private S3 bucket.", messages.ERROR
            )
            return

        video = assets[0]
        copy, _ = YouTubeLessonCopy.objects.get_or_create(
            video=video,
            defaults={
                "channel_id": settings.ACADEMY_YOUTUBE_CHANNEL_ID,
                "source_bucket": settings.ACADEMY_MEDIA_BUCKET,
                "source_key": video.aws_media_key,
            },
        )
        if copy.status == copy.Status.COMPLETE or (copy.lease_until and copy.lease_until > timezone.now()):
            self.message_user(request, "This video already has a YouTube copy or an upload is in progress.")
            return
        try:
            upload_private_youtube_copy.delay(copy.pk)
        except OperationalError:
            self.message_user(
                request, "The upload queue is unavailable. Select the video and try again later.", messages.ERROR
            )
        else:
            self.message_user(
                request, "Private YouTube copy queued. Check the video record for the result.", messages.SUCCESS
            )

    def get_fieldsets(self, request, obj=None):
        sections = super().get_fieldsets(request, obj)
        if request.user.is_superuser and obj and obj.provider == VideoAsset.Provider.S3:
            return sections + (("Private YouTube copy", {"fields": ("youtube_copy_status",)}),)
        return sections

    @admin.display(description="Copy status")
    def youtube_copy_status(self, obj):
        copy = getattr(obj, "youtube_copy", None)
        if copy is None:
            return "No copy requested."
        if copy.status == copy.Status.COMPLETE:
            return format_html(
                '<a href="https://studio.youtube.com/video/{}/edit" rel="noopener noreferrer" target="_blank">'
                "Open private copy in YouTube Studio</a>. "
                "Keep this copy restricted to authorised staff. Students watch the paid lesson in Amaris.",
                copy.youtube_video_id,
            )
        return copy.issue or copy.get_status_display()

    def get_form(self, request, obj=None, **kwargs):
        base = super().get_form(request, obj, **kwargs)

        class RequestVideoForm(base):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, user=request.user, **kwargs)

        return RequestVideoForm

    def get_urls(self):
        return [
            path(
                "begin-upload/", self.admin_site.admin_view(begin_admin_upload), name="content_videoasset_begin_upload"
            ),
        ] + super().get_urls()

    list_display = (
        "title",
        "provider",
        "duration_seconds",
        "submitted_by",
        "allow_preview",
        "is_published",
        "updated_at",
    )
    list_filter = PublishableAdmin.list_filter + (
        "provider",
        "allow_preview",
        ("submitted_by", admin.EmptyFieldListFilter),
    )
    list_editable = ("allow_preview", "is_published")
    search_fields = ("title", "youtube_video_id", "youtube_url", "transcript", "submitted_by__email")
    list_select_related = ("submitted_by",)
    readonly_fields = ("id", "submitted_by", "created_at", "updated_at", "youtube_copy_status")
    fieldsets = (
        (
            "Video",
            {"fields": ("id", "title", "provider", "upload_ticket", "submitted_by", "duration_seconds", "thumbnail")},
        ),
        ("Private YouTube", {"fields": ("youtube_video_id", "youtube_url")}),
        ("Existing video file and captions", {"fields": ("source_file", "captions_file")}),
        ("Learning content", {"fields": ("transcript", "allow_preview")}),
        ("Publishing", {"fields": ("is_published", "publish_at")}),
        ("Audit", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )


@admin.register(YouTubeLessonCopy)
class YouTubeLessonCopyAdmin(TimeStampedAdmin):
    list_display = ("video", "status", "updated_at")
    list_select_related = ("video",)
    fields = ("video", "status", "issue", "updated_at")
    readonly_fields = fields

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ResourceAsset)
class ResourceAssetAdmin(PublishableAdmin):
    form = CoursePartForm
    formfield_overrides = COURSE_RESOURCE_WIDGETS
    list_display = ("title", "resource_type", "course", "lesson", "student_download_allowed", "is_published")
    list_filter = PublishableAdmin.list_filter + ("resource_type", "student_download_allowed", "course")
    search_fields = ("title", "description", "course__title", "lesson__title")
    autocomplete_fields = ("course", "lesson")


@admin.register(PricingPlan)
class PricingPlanAdmin(PublishableAdmin):
    list_display = ("name", "price", "billing_label", "featured", "order", "is_published")
    list_editable = ("featured", "order", "is_published")
    search_fields = ("name", "description")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Testimonial)
class TestimonialAdmin(PublishableAdmin):
    list_display = ("student_name", "student_context", "rating", "order", "is_published")
    list_editable = ("order", "is_published")
    search_fields = ("student_name", "student_context", "quote")


@admin.register(FAQ)
class FAQAdmin(PublishableAdmin):
    list_display = ("question", "category", "order", "is_published")
    list_filter = PublishableAdmin.list_filter + ("category",)
    list_editable = ("order", "is_published")
    search_fields = ("question", "answer", "category")


class SuperuserMarketingAdmin:
    def _allowed(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_module_permission(self, request):
        return self._allowed(request)

    def has_view_permission(self, request, obj=None):
        return self._allowed(request)

    def has_add_permission(self, request, obj=None):
        return self._allowed(request)

    def has_change_permission(self, request, obj=None):
        return self._allowed(request)

    def has_delete_permission(self, request, obj=None):
        return self._allowed(request)


class PrivateAnnouncementFileInput(DirectUploadInputMixin, forms.ClearableFileInput):
    purpose = "admin-announcement"

    def is_initial(self, value):
        return bool(value and readable(value.name))


class AnnouncementAttachmentForm(forms.ModelForm):
    class Meta:
        model = AnnouncementMedia
        fields = "__all__"
        widgets = {"file": PrivateAnnouncementFileInput}

    def clean_file(self):
        file = self.cleaned_data.get("file")
        if isinstance(file, UploadedFile) and not upload_ready():
            raise forms.ValidationError(
                "Private announcement storage is not configured. Save the notice without this attachment and ask "
                "an administrator to configure storage."
            )
        return file


class AnnouncementMediaInline(SuperuserMarketingAdmin, admin.TabularInline):
    form = AnnouncementAttachmentForm
    model = AnnouncementMedia
    extra = 0
    fields = ("kind", "title", "file", "order")


@admin.register(Announcement)
class AnnouncementAdmin(SuperuserMarketingAdmin, PublishableAdmin):
    list_display = ("title", "priority", "expires_at", "is_published", "updated_at")
    list_editable = ("priority", "is_published")
    search_fields = ("title", "message")
    inlines = (AnnouncementMediaInline,)


@admin.register(AnnouncementMedia)
class AnnouncementMediaAdmin(SuperuserMarketingAdmin, TimeStampedAdmin):
    form = AnnouncementAttachmentForm
    list_display = ("title", "announcement", "kind", "order", "created_at")
    list_filter = ("kind",)
    search_fields = ("title", "announcement__title")
    autocomplete_fields = ("announcement",)


@admin.register(ContactEnquiry)
class ContactEnquiryAdmin(TimeStampedAdmin):
    list_display = ("subject", "name", "email", "status", "ai_reply_status", "assigned_to", "created_at")
    list_filter = ("status", "ai_reply_status", "created_at", "assigned_to")
    list_editable = ("status", "assigned_to")
    search_fields = ("name", "email", "phone", "subject", "message")
    exclude = ("ai_reply_attempts", "ai_reply_next_at")
    readonly_fields = (
        "name",
        "email",
        "phone",
        "subject",
        "message",
        "country",
        "province",
        "city",
        "ai_reply_status",
        "ai_reply_text",
        "created_at",
        "updated_at",
    )
    actions = ("mark_in_progress", "mark_resolved")
    date_hierarchy = "created_at"

    @admin.action(description="Mark selected enquiries in progress")
    def mark_in_progress(self, request, queryset):
        queryset.update(status=ContactEnquiry.Status.IN_PROGRESS)

    @admin.action(description="Mark selected enquiries resolved")
    def mark_resolved(self, request, queryset):
        queryset.update(status=ContactEnquiry.Status.RESOLVED, resolved_at=timezone.now())


class EnrollmentInline(admin.TabularInline):
    model = Enrollment
    extra = 0
    fields = ("course", "status", "progress_percent", "enrolled_at", "completed_at")
    readonly_fields = ("enrolled_at",)


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    fields = ("reference", "course", "provider", "amount", "currency", "status", "paid_at")
    readonly_fields = ("reference", "course", "provider", "amount", "currency", "status", "paid_at")
    can_delete = False


@admin.register(StudentRecord)
class StudentRecordAdmin(TimeStampedAdmin):
    list_display = ("email", "first_name", "last_name", "curriculum", "academic_level", "institution", "is_active")
    list_filter = ("is_active", "curriculum", "academic_level", "institution")
    list_editable = ("is_active",)
    search_fields = ("email", "first_name", "last_name", "mobile", "institution", "supabase_user_id")
    readonly_fields = ("supabase_user_id", "email", "created_at", "updated_at")
    inlines = (EnrollmentInline, PaymentInline)

    def has_add_permission(self, request):
        return False


@admin.register(Enrollment)
class EnrollmentAdmin(TimeStampedAdmin):
    list_display = ("student", "course", "status", "progress_percent", "enrolled_at")
    list_filter = ("status", "course", "enrolled_at")
    search_fields = ("student__email", "student__first_name", "student__last_name", "course__title")
    autocomplete_fields = ("student", "course")
    readonly_fields = ("enrolled_at", "created_at", "updated_at")


@admin.register(Payment)
class PaymentAdmin(TimeStampedAdmin):
    list_display = (
        "reference",
        "student",
        "course",
        "provider",
        "amount",
        "currency",
        "status",
        "gateway_verified_at",
    )
    list_filter = ("status", "provider", "currency", "gateway_verified_at", "paid_at", "created_at")
    search_fields = ("reference", "provider_reference", "student__email", "course__title")
    autocomplete_fields = ("student", "course", "enrollment")
    readonly_fields = (
        "reference",
        "student",
        "course",
        "enrollment",
        "provider",
        "provider_reference",
        "amount",
        "currency",
        "status",
        "paid_at",
        "gateway_verified_at",
        "verification_source",
        "raw_response",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        if not request.user.is_superuser:
            return [field for field in fields if field != "raw_response"]
        return fields

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaymentReconciliationRun)
class PaymentReconciliationRunAdmin(TimeStampedAdmin):
    list_display = (
        "started_at",
        "status",
        "payments_scanned",
        "enrollments_repaired",
        "unresolved_count",
        "completed_at",
    )
    list_filter = ("status", "started_at")
    readonly_fields = (
        "id",
        "status",
        "started_at",
        "completed_at",
        "payments_scanned",
        "enrollments_repaired",
        "unresolved_count",
        "error_code",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class TutorAvailabilitySlotAdminForm(forms.ModelForm):
    """Select the number of paid Zoom hours; derive the end time server-side."""

    duration_hours = forms.IntegerField(
        min_value=1,
        max_value=LIVE_CLASS_MAX_HOURS,
        initial=1,
        label="Number of session hours",
        help_text=f"Choose 1 to {LIVE_CLASS_MAX_HOURS} full hours; R250 per hour.",
    )

    class Meta:
        model = TutorAvailabilitySlot
        exclude = ("ends_at",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.duration_hours:
            self.fields["duration_hours"].initial = self.instance.duration_hours

    def clean_zoom_join_url(self):
        url = self.cleaned_data["zoom_join_url"]
        if url and url != self.initial.get("zoom_join_url") and (problem := zoom_link_problem(url)):
            raise forms.ValidationError(problem)
        promised = (LiveClassBooking.Status.PENDING_PAYMENT, LiveClassBooking.Status.CONFIRMED)
        if not url and self.instance.pk and self.instance.bookings.filter(status__in=promised).exists():
            raise forms.ValidationError("A student has this class booked, so it needs a Zoom link.")
        return url

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("starts_at")
        hours = cleaned_data.get("duration_hours")
        if start is not None and hours is not None:
            new_end = start + timedelta(hours=hours)
            if self.instance.pk:
                old = TutorAvailabilitySlot.objects.get(pk=self.instance.pk)
                # A booked session must not silently change its length or time
                # after a student has started paying for the original booking.
                reserved = old.bookings.filter(
                    status__in=(
                        LiveClassBooking.Status.REQUESTED,
                        LiveClassBooking.Status.PENDING_PAYMENT,
                        LiveClassBooking.Status.CONFIRMED,
                        LiveClassBooking.Status.PAYMENT_REVIEW,
                        LiveClassBooking.Status.COMPLETED,
                    )
                ).exists()
                if reserved and (
                    start != old.starts_at or new_end != old.ends_at or cleaned_data.get("tutor") != old.tutor
                ):
                    raise forms.ValidationError("A reserved or paid class cannot change tutor, duration or start time.")
            self.instance.ends_at = new_end
        return cleaned_data


@admin.register(TutorAvailabilitySlot)
class TutorAvailabilitySlotAdmin(TimeStampedAdmin):
    form = TutorAvailabilitySlotAdminForm
    readonly_fields = (*TimeStampedAdmin.readonly_fields, "ends_at", "duration_notice")
    fields = (
        "tutor",
        "programme",
        "subject",
        "level",
        "starts_at",
        "duration_hours",
        "ends_at",
        "duration_notice",
        "zoom_join_url",
        "is_active",
        "created_at",
        "updated_at",
    )

    @admin.display(description="Class duration")
    def duration_notice(self, obj):
        return "The end time is automatically calculated from the start time and selected hours."

    list_display = (
        "tutor",
        "programme",
        "subject",
        "level",
        "starts_at",
        "ends_at",
        "duration_hours",
        "is_active",
        "requested",
    )
    list_filter = ("programme", "subject", "level", "is_active", "requested", "starts_at")
    search_fields = (
        "tutor__username",
        "tutor__first_name",
        "tutor__last_name",
        "level",
    )
    autocomplete_fields = ("tutor",)
    list_editable = ("is_active",)
    ordering = ("starts_at",)


class RecordingProblemFilter(admin.SimpleListFilter):
    title = "class recording"
    parameter_name = "recording"

    def lookups(self, request, model_admin):
        return (("saved", "Video saved"), ("problem", "Class ended without a video"))

    def queryset(self, request, queryset):
        if self.value() == "saved":
            return queryset.filter(recordings__saved_at__isnull=False).distinct()
        if self.value() == "problem":
            return queryset.filter(
                status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED),
                recording_agreed_at__isnull=False,
                slot__ends_at__lt=timezone.now(),
            ).exclude(recordings__saved_at__isnull=False)
        return queryset


class BookingConfirmationFilter(admin.SimpleListFilter):
    title = "confirmation emails"
    parameter_name = "confirmations"

    def lookups(self, request, model_admin):
        return (("accepted", "All three accepted"), ("pending", "Awaiting one or more"))

    def queryset(self, request, queryset):
        pending = (
            Q(confirmation_sent_at__isnull=True)
            | Q(tutor_confirmation_sent_at__isnull=True)
            | Q(admin_confirmation_sent_at__isnull=True)
        )
        if self.value() == "accepted":
            return queryset.exclude(pending)
        if self.value() == "pending":
            return queryset.filter(
                pending,
                status=LiveClassBooking.Status.CONFIRMED,
                paid_at__isnull=False,
                gateway_verified_at__isnull=False,
            )
        return queryset


@admin.register(BookingAdminEmail)
class BookingAdminEmailAdmin(admin.ModelAdmin):
    """The super admin's booking emails, exactly as they were sent."""

    list_display = ("created_at", "event", "student", "tutor", "class_time", "sent_at", "s3_saved_at")
    list_filter = ("event", "created_at")
    date_hierarchy = "created_at"
    list_select_related = ("booking__student", "booking__slot__tutor")
    search_fields = (
        "subject",
        "body",
        "booking__reference",
        "booking__student__email",
        "booking__slot__tutor__email",
    )
    fields = ("event", "booking", "recipients", "subject", "body", "created_at", "sent_at", "s3_saved_at", "s3_key")
    fields += ("last_error",)

    @admin.display(description="Student")
    def student(self, obj):
        return f"{obj.booking.student.first_name} {obj.booking.student.last_name}"

    @admin.display(description="Tutor")
    def tutor(self, obj):
        return obj.booking.slot.tutor_display_name

    @admin.display(description="Class time", ordering="booking__slot__starts_at")
    def class_time(self, obj):
        return obj.booking.slot.starts_at

    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LiveClassRecording)
class LiveClassRecordingAdmin(admin.ModelAdmin):
    """Every saved class video. Only super admins see all of them."""

    list_display = ("class_time", "student", "tutor", "topic", "size", "saved_at", "hidden_at", "watch")
    list_filter = ("saved_at", ("hidden_at", admin.EmptyFieldListFilter))
    date_hierarchy = "saved_at"
    list_select_related = ("booking__student", "booking__slot__tutor")
    search_fields = ("booking__reference", "booking__topic", "booking__student__email", "booking__slot__tutor__email")
    fields = ("booking", "class_time", "student", "tutor", "size", "saved_at", "hidden_at", "s3_key", "watch")

    @admin.display(description="Student")
    def student(self, obj):
        return f"{obj.booking.student.first_name} {obj.booking.student.last_name}"

    @admin.display(description="Tutor")
    def tutor(self, obj):
        return obj.booking.slot.tutor_display_name

    @admin.display(description="Class time", ordering="booking__slot__starts_at")
    def class_time(self, obj):
        return obj.booking.slot.starts_at

    @admin.display(description="Topic")
    def topic(self, obj):
        return obj.booking.topic

    @admin.display(description="Size", ordering="size_bytes")
    def size(self, obj):
        return filesizeformat(obj.size_bytes)

    @admin.display(description="Video")
    def watch(self, obj):
        if not saved_recordings().filter(pk=obj.pk).exists():
            return "Deleted after its keeping time" if obj.saved_at else "Upload not finished"
        url = reverse("admin:content_liveclassrecording_watch", args=[obj.pk])
        return format_html('<a href="{}" target="_blank" rel="noopener">Watch</a>', url)

    def get_urls(self):
        watch = self.admin_site.admin_view(self.open_video)
        return [path("<int:pk>/watch/", watch, name="content_liveclassrecording_watch"), *super().get_urls()]

    def open_video(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        recording = get_object_or_404(saved_recordings(), pk=pk)
        response = HttpResponseRedirect(watch_url(recording))
        response["Cache-Control"] = "private, no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response

    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LiveClassBooking)
class LiveClassBookingAdmin(ArchivedInvoiceAdminMixin, TimeStampedAdmin):
    list_display = (
        "reference",
        "student",
        "slot",
        "topic",
        "amount",
        "status",
        "payment_provider",
        "gateway_verified_at",
        "confirmation_sent_at",
        "tutor_confirmation_sent_at",
        "admin_confirmation_sent_at",
        "reminder_sent_at",
    )
    list_filter = (
        BookingConfirmationFilter,
        RecordingProblemFilter,
        "status",
        "payment_provider",
        "programme",
        "subject",
        "slot__starts_at",
    )
    search_fields = (
        "reference",
        "provider_reference",
        "student__email",
        "student__first_name",
        "student__last_name",
        "topic",
        "invoice_number",
    )
    readonly_fields = (
        "id",
        "reference",
        "idempotency_key",
        "student",
        "slot",
        "programme",
        "subject",
        "level",
        "topic",
        "amount",
        "currency",
        "status",
        "hold_expires_at",
        "payment_provider",
        "provider_reference",
        "paid_at",
        "gateway_verified_at",
        "invoice_number",
        "archived_invoice",
        "confirmation_sent_at",
        "tutor_confirmation_sent_at",
        "admin_confirmation_sent_at",
        "reminder_sent_at",
        "tutor_answered_at",
        "decline_reason",
        "request_sent_at",
        "answer_sent_at",
        "recording_agreed_at",
        "recording_reminders",
        "created_at",
        "updated_at",
    )
    fieldsets = (
        ("Booking", {"fields": ("reference", "student", "slot", "programme", "subject", "level", "topic", "status")}),
        (
            "Tutor's answer",
            {
                "description": "Filled in when the student asked for a time that the tutor had not published.",
                "fields": ("tutor_answered_at", "decline_reason", "request_sent_at", "answer_sent_at"),
            },
        ),
        (
            "Class recording",
            {
                "description": "The videos are under Class recordings. Tutors get up to three upload reminders.",
                "fields": ("recording_agreed_at", "recording_reminders"),
            },
        ),
        (
            "Payment and invoice",
            {
                "fields": (
                    "payment_provider",
                    "provider_reference",
                    "amount",
                    "currency",
                    "paid_at",
                    "gateway_verified_at",
                    "invoice_number",
                    "archived_invoice",
                )
            },
        ),
        (
            "Email delivery",
            {
                "description": "Each timestamp records when the email backend accepted that message.",
                "fields": (
                    "confirmation_sent_at",
                    "tutor_confirmation_sent_at",
                    "admin_confirmation_sent_at",
                    "reminder_sent_at",
                ),
            },
        ),
        (
            "Audit",
            {
                "fields": ("id", "idempotency_key", "hold_expires_at", "created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    actions = ("verify_paystack_payment", "mark_verified_class_completed")

    def has_verify_payment_permission(self, request):
        return self.has_view_permission(request) and request.user.has_perm("content.verify_liveclassbooking")

    @admin.action(permissions=("verify_payment",), description="Recheck one booking payment with Paystack")
    def verify_paystack_payment(self, request, queryset):
        bookings = list(queryset[:2])
        if len(bookings) != 1:
            self.message_user(request, "Select one booking to recheck.", messages.WARNING)
            return
        booking = bookings[0]
        if booking.payment_provider != LiveClassBooking.PaymentProvider.PAYSTACK:
            self.message_user(
                request, "PayFast verification is recorded by its server payment notification.", messages.INFO
            )
            return
        if booking.gateway_verified_at:
            self.message_user(request, "Gateway verification is already recorded for this booking.", messages.INFO)
            return
        try:
            result = process_paystack_live_class_payment(booking.reference)
        except paystack.PaystackUnavailable:
            self.message_user(request, "Paystack verification is temporarily unavailable.", messages.WARNING)
        except PaymentSecurityError:
            self.message_user(request, "Paystack has not verified this booking payment.", messages.WARNING)
        else:
            if result == LiveClassBooking.Status.CONFIRMED:
                self.log_change(request, booking, "Rechecked and verified payment with Paystack.")
                self.message_user(request, "Paystack payment verified and booking confirmed.", messages.SUCCESS)
            elif result == LiveClassBooking.Status.PAYMENT_REVIEW:
                self.log_change(request, booking, "Rechecked Paystack payment. Booking requires review.")
                self.message_user(request, "Paystack payment verified. This booking requires review.", messages.WARNING)
            else:
                self.message_user(request, "The booking payment status could not be confirmed.", messages.WARNING)

    @admin.action(permissions=("change",), description="Confirm completed class after payment and attendance review")
    def mark_verified_class_completed(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, "Superuser approval is required.", messages.ERROR)
            return
        completed = 0
        for booking in queryset.select_related("slot"):
            if (
                booking.status == LiveClassBooking.Status.CONFIRMED
                and booking.gateway_verified_at
                and booking.paid_at
                and booking.slot.ends_at <= timezone.now()
            ):
                booking.status = LiveClassBooking.Status.COMPLETED
                booking.save(update_fields=("status", "updated_at"))
                completed += 1
        self.message_user(request, f"Reviewed and marked {completed} class(es) completed.", messages.SUCCESS)


class VideoRequestDocumentInline(admin.TabularInline):
    model = VideoRequestDocument
    extra = 0
    can_delete = False
    fields = ("original_name", "content_type", "size_bytes", "sha256", "storage_path", "created_at")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(VideoRequestDocument)
class VideoRequestDocumentAdmin(TimeStampedAdmin):
    list_display = ("original_name", "request", "content_type", "size_bytes", "created_at")
    list_filter = ("content_type", "created_at")
    search_fields = ("original_name", "request__reference", "request__student__email")
    readonly_fields = (
        "request",
        "original_name",
        "storage_path",
        "content_type",
        "size_bytes",
        "sha256",
        "created_at",
        "updated_at",
    )
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(VideoRequest)
class VideoRequestAdmin(ArchivedInvoiceAdminMixin, TimeStampedAdmin):
    list_display = (
        "ticket_number",
        "student",
        "request_type",
        "programme",
        "subject",
        "level",
        "status",
        "assigned_tutor",
        "queue_entered_at",
        "video_ready_at",
    )
    list_filter = ("status", "request_type", "programme", "subject", "video_provider", "created_at")
    search_fields = (
        "reference",
        "ticket_number",
        "student__email",
        "student__first_name",
        "student__last_name",
        "topic",
        "invoice_number",
    )
    autocomplete_fields = ("assigned_tutor", "uploaded_video")
    readonly_fields = (
        "id",
        "reference",
        "idempotency_key",
        "student",
        "programme",
        "subject",
        "level",
        "topic",
        "request_type",
        "instructions",
        "explanation_style",
        "preferred_duration_minutes",
        "amount",
        "currency",
        "payment_expires_at",
        "provider_reference",
        "paid_at",
        "gateway_verified_at",
        "queue_entered_at",
        "priority_paid_at",
        "ticket_number",
        "invoice_number",
        "archived_invoice",
        "confirmation_sent_at",
        "position_one_sent_at",
        "recording_sent_at",
        "ready_notification_sent_at",
        "created_at",
        "updated_at",
    )
    fieldsets = (
        (
            "Student request",
            {
                "fields": (
                    "reference",
                    "ticket_number",
                    "student",
                    "request_type",
                    "programme",
                    "subject",
                    "level",
                    "topic",
                    "instructions",
                    "explanation_style",
                    "preferred_duration_minutes",
                )
            },
        ),
        (
            "Tutor fulfilment",
            {
                "fields": (
                    "status",
                    "assigned_tutor",
                    "uploaded_video",
                    "video_provider",
                    "video_external_id",
                    "video_ready_at",
                )
            },
        ),
        (
            "Verified payment and queue",
            {
                "fields": (
                    "amount",
                    "currency",
                    "payment_expires_at",
                    "provider_reference",
                    "paid_at",
                    "gateway_verified_at",
                    "queue_entered_at",
                    "priority_paid_at",
                    "invoice_number",
                    "archived_invoice",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Notifications and audit",
            {
                "fields": (
                    "confirmation_sent_at",
                    "position_one_sent_at",
                    "recording_sent_at",
                    "ready_notification_sent_at",
                    "id",
                    "idempotency_key",
                    "created_at",
                    "updated_at",
                ),
                "classes": ("collapse",),
            },
        ),
    )
    inlines = (VideoRequestDocumentInline,)

    def save_model(self, request, obj, form, change):
        if obj.status == VideoRequest.Status.READY and obj.video_ready_at is None:
            obj.video_ready_at = timezone.now()
        super().save_model(request, obj, form, change)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


from . import tutor_application_admin as _tutor_application_admin  # noqa: E402,F401


@admin.register(WebVitalBucket)
class WebVitalBucketAdmin(admin.ModelAdmin):
    """Superuser-only p75 trend view; never expose individual measurements."""

    change_list_template = "admin/content/webvitalbucket/change_list.html"
    list_display = ("day", "release", "metric", "route", "device", "network", "bucket", "count")
    list_filter = ("release", "metric", "device", "network", "day")
    ordering = ("-day", "route", "metric")
    list_per_page = 30

    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        urls = super().get_urls()
        return [
            path(
                "report/",
                self.admin_site.admin_view(self.report),
                name="content_webvitalbucket_report",
            )
        ] + urls

    def report(self, request):
        if not self.has_view_permission(request):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied()
        from .rum import summarize_p75, summarize_weekly_p75

        context = {
            **self.admin_site.each_context(request),
            "title": "Real-user Web Vitals, trailing 28 days",
            "rows": summarize_p75(days=28, min_samples=20),
            "weekly": summarize_weekly_p75(weeks=4, min_samples=20),
            "opts": self.model._meta,
        }
        return TemplateResponse(request, "admin/content/webvitalbucket/report.html", context)


from . import library_admin  # noqa: E402,F401
from .tutor_academic_models import TutorAcademicRecord  # noqa: E402


@admin.register(TutorAcademicRecord)
class TutorAcademicRecordAdmin(admin.ModelAdmin):
    """Superuser-only academic audit. Changes go through the tutor-owned API."""

    list_display = ("booking", "recorded_by", "attendance", "homework", "score", "updated_at")
    list_filter = ("attendance", "homework")
    readonly_fields = (
        "booking",
        "recorded_by",
        "attendance",
        "homework",
        "score",
        "homework_original_name",
        "homework_submitted_at",
        "homework_primary_at",
        "homework_backup_at",
        "homework_backup_attempts",
        "homework_backup_retry_at",
        "zoom_joined_at",
        "updated_at",
    )
    fields = readonly_fields
    list_select_related = ("booking", "recorded_by")

    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


from . import tutor_personnel_admin  # noqa: E402,F401
from .tutor_academic_models import TutorZoomPresence  # noqa: E402


@admin.register(TutorZoomPresence)
class TutorZoomPresenceAdmin(admin.ModelAdmin):
    list_display = ("booking", "tutor", "changed_at", "present")
    list_select_related = ("booking", "tutor")
    readonly_fields = list_display
    actions = None

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TutorTeachingScope)
class TutorTeachingScopeAdmin(admin.ModelAdmin):
    list_display = ("tutor", "curriculum", "level", "active", "updated_at")
    list_filter = ("curriculum", "active")
    list_select_related = ("tutor",)
    autocomplete_fields = ("tutor",)
    search_fields = ("tutor__email", "tutor__username", "level")

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False  # Deactivate to retain when the assignment was last updated.


from . import (  # noqa: E402
    math_activity_review_admin,  # noqa: F401
    math_correction_notification_admin,  # noqa: F401
)
