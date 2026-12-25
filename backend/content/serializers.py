from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import (
    FAQ,
    Announcement,
    AnnouncementMedia,
    ContactEnquiry,
    Course,
    CourseCategory,
    CourseModule,
    Lesson,
    NavigationItem,
    Page,
    PageSection,
    PricingPlan,
    SiteSettings,
    Testimonial,
)
from .services.enquiry_autoreply import queue_ai_reply


class AbsoluteFileMixin:
    context: dict[str, Any]

    def file_url(self, field) -> str | None:
        if not field:
            return None
        try:
            url = field.url
        except (ValueError, AttributeError):
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(url) if request and url.startswith("/") else url


class SiteSettingsSerializer(AbsoluteFileMixin, serializers.ModelSerializer):
    logo_url = serializers.SerializerMethodField()
    favicon_url = serializers.SerializerMethodField()

    class Meta:
        model = SiteSettings
        exclude = ("created_at", "updated_at", "maintenance_mode")

    @extend_schema_field(OpenApiTypes.URI)
    def get_logo_url(self, obj) -> str | None:
        return self.file_url(obj.logo)

    @extend_schema_field(OpenApiTypes.URI)
    def get_favicon_url(self, obj) -> str | None:
        return self.file_url(obj.favicon)


class NavigationItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = NavigationItem
        fields = ("id", "label", "url", "location", "order", "open_in_new_tab")


class PageSectionSerializer(AbsoluteFileMixin, serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = PageSection
        fields = (
            "id",
            "section_key",
            "eyebrow",
            "heading",
            "body",
            "image_url",
            "call_to_action_label",
            "call_to_action_url",
            "content",
            "order",
        )

    @extend_schema_field(OpenApiTypes.URI)
    def get_image_url(self, obj) -> str | None:
        return self.file_url(obj.image)


class PageSerializer(AbsoluteFileMixin, serializers.ModelSerializer):
    hero_image_url = serializers.SerializerMethodField()
    sections = serializers.SerializerMethodField()

    class Meta:
        model = Page
        fields = (
            "id",
            "title",
            "slug",
            "summary",
            "hero_image_url",
            "meta_title",
            "meta_description",
            "template_key",
            "sections",
        )

    @extend_schema_field(OpenApiTypes.URI)
    def get_hero_image_url(self, obj) -> str | None:
        return self.file_url(obj.hero_image)

    @extend_schema_field(PageSectionSerializer(many=True))
    def get_sections(self, obj) -> list[dict]:
        sections = [section for section in obj.sections.all() if section.is_live]
        return PageSectionSerializer(sections, many=True, context=self.context).data


class CourseCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseCategory
        fields = ("id", "name", "slug", "description", "order")


class LessonSummarySerializer(serializers.ModelSerializer):
    has_video = serializers.SerializerMethodField()
    is_free_preview = serializers.SerializerMethodField()

    class Meta:
        model = Lesson
        fields = (
            "id",
            "title",
            "slug",
            "summary",
            "duration_minutes",
            "order",
            "is_free_preview",
            "has_video",
        )

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_has_video(self, obj) -> bool:
        return obj.video_id is not None

    def get_is_free_preview(self, obj) -> bool:
        return False


class CourseModuleSerializer(serializers.ModelSerializer):
    lessons = serializers.SerializerMethodField()

    class Meta:
        model = CourseModule
        fields = ("id", "title", "description", "order", "lessons")

    @extend_schema_field(LessonSummarySerializer(many=True))
    def get_lessons(self, obj) -> list[dict]:
        lessons = [lesson for lesson in obj.lessons.all() if lesson.is_live]
        return LessonSummarySerializer(lessons, many=True, context=self.context).data


class CourseSerializer(AbsoluteFileMixin, serializers.ModelSerializer):
    category = CourseCategorySerializer(read_only=True)
    cover_image_url = serializers.SerializerMethodField()
    modules = serializers.SerializerMethodField()
    lesson_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Course
        fields = (
            "id",
            "category",
            "title",
            "slug",
            "short_description",
            "description",
            "curriculum",
            "academic_level",
            "price",
            "compare_at_price",
            "cover_image_url",
            "outcomes",
            "estimated_hours",
            "featured",
            "lesson_count",
            "modules",
        )

    @extend_schema_field(OpenApiTypes.URI)
    def get_cover_image_url(self, obj) -> str | None:
        return self.file_url(obj.cover_image)

    @extend_schema_field(CourseModuleSerializer(many=True))
    def get_modules(self, obj) -> list[dict]:
        modules = [module for module in obj.modules.all() if module.is_published]
        return CourseModuleSerializer(modules, many=True, context=self.context).data


class CourseSummarySerializer(AbsoluteFileMixin, serializers.ModelSerializer):
    category = CourseCategorySerializer(read_only=True)
    cover_image_url = serializers.SerializerMethodField()
    lesson_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Course
        fields = (
            "id",
            "category",
            "title",
            "slug",
            "short_description",
            "curriculum",
            "academic_level",
            "price",
            "compare_at_price",
            "cover_image_url",
            "estimated_hours",
            "featured",
            "lesson_count",
        )

    @extend_schema_field(OpenApiTypes.URI)
    def get_cover_image_url(self, obj) -> str | None:
        return self.file_url(obj.cover_image)


class PricingPlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = PricingPlan
        exclude = ("created_at", "updated_at", "is_published", "publish_at")


class TestimonialSerializer(AbsoluteFileMixin, serializers.ModelSerializer):
    photo_url = serializers.SerializerMethodField()

    class Meta:
        model = Testimonial
        fields = ("id", "student_name", "student_context", "quote", "photo_url", "rating", "order")

    @extend_schema_field(OpenApiTypes.URI)
    def get_photo_url(self, obj) -> str | None:
        return self.file_url(obj.photo)


class FAQSerializer(serializers.ModelSerializer):
    class Meta:
        model = FAQ
        fields = ("id", "question", "answer", "category", "order")


class AnnouncementMediaSerializer(serializers.ModelSerializer):
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = AnnouncementMedia
        fields = ("id", "title", "kind", "order", "download_url")

    @extend_schema_field(OpenApiTypes.URI)
    def get_download_url(self, obj):
        request = self.context.get("request")
        path = f"/api/v1/marketing-media/{obj.pk}/"
        return request.build_absolute_uri(path) if request else path


class AnnouncementSerializer(serializers.ModelSerializer):
    media = AnnouncementMediaSerializer(many=True, read_only=True)

    class Meta:
        model = Announcement
        fields = ("id", "title", "message", "link_label", "link_url", "priority", "expires_at", "media")


class AmarisAssistantRequestSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=1200, trim_whitespace=True)


class AmarisAssistantResponseSerializer(serializers.Serializer):
    answer = serializers.CharField()


class ContactEnquirySerializer(serializers.ModelSerializer):
    provinceOther = serializers.CharField(required=False, allow_blank=True, max_length=160, write_only=True)
    cityOther = serializers.CharField(required=False, allow_blank=True, max_length=160, write_only=True)

    def validate(self, attrs):
        from .locations import normalize_location

        return normalize_location(attrs)

    class Meta:
        model = ContactEnquiry
        fields = (
            "name",
            "email",
            "phone",
            "subject",
            "message",
            "country",
            "province",
            "city",
            "provinceOther",
            "cityOther",
        )
        extra_kwargs = {
            field: {
                "required": True,
                "allow_blank": False,
                "allow_null": False,
                "trim_whitespace": True,
                "error_messages": {"required": message, "blank": message, "null": message},
            }
            for field, message in {
                "name": "Please enter your full name.",
                "email": "Please enter your email address.",
                "phone": "Please enter your phone number.",
                "subject": "Please choose an enquiry type.",
                "message": "Please enter your message.",
            }.items()
        }

    def validate_message(self, value):
        if len(value) < 20:
            raise serializers.ValidationError("Please provide at least 20 characters.")
        return value

    def create(self, validated_data):
        enquiry = super().create(validated_data)
        queue_ai_reply(enquiry)
        return enquiry


class SiteBootstrapSerializer(serializers.Serializer):
    settings = SiteSettingsSerializer(allow_null=True)
    navigation = NavigationItemSerializer(many=True)
    announcements = AnnouncementSerializer(many=True)


class CourseIdentitySerializer(serializers.Serializer):
    slug = serializers.SlugField()
    title = serializers.CharField()
    first_lesson_slug = serializers.SlugField(allow_blank=True, required=False)


class ResumeLessonSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    slug = serializers.SlugField()
    title = serializers.CharField()
    module = serializers.CharField()


class ResumeSerializer(serializers.Serializer):
    course_slug = serializers.SlugField()
    enrollment_status = serializers.CharField()
    progress_percent = serializers.IntegerField()
    last_position_seconds = serializers.IntegerField()
    last_lesson = ResumeLessonSerializer(allow_null=True)
    progress_updated_at = serializers.DateTimeField(allow_null=True)


class StudentCourseEnrollmentSerializer(serializers.Serializer):
    course = CourseIdentitySerializer()
    resume = ResumeSerializer()


class LessonVideoSerializer(serializers.Serializer):
    provider = serializers.CharField()
    youtube_video_id = serializers.CharField(allow_blank=True)
    playback_url = serializers.URLField(allow_blank=True)
    duration_seconds = serializers.IntegerField()


class StudentLessonSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    slug = serializers.SlugField()
    title = serializers.CharField()
    summary = serializers.CharField(allow_blank=True)
    lesson_body = serializers.CharField(allow_blank=True)
    duration_minutes = serializers.IntegerField()
    module = serializers.CharField()
    video = LessonVideoSerializer(allow_null=True)


class CourseLessonLinkSerializer(serializers.Serializer):
    slug = serializers.SlugField()
    title = serializers.CharField()
    duration_minutes = serializers.IntegerField()
    module_title = serializers.CharField()


class CourseFileSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()
    type = serializers.CharField()


class StudentLessonResponseSerializer(serializers.Serializer):
    course_slug = serializers.SlugField()
    course_title = serializers.CharField()
    lessons = CourseLessonLinkSerializer(many=True)
    files = CourseFileSerializer(many=True)
    lesson = StudentLessonSerializer()
    resume = ResumeSerializer()


class AcceptanceSeedResponseSerializer(serializers.Serializer):
    student = serializers.CharField()
    course_slug = serializers.SlugField()
    lesson_slug = serializers.SlugField()
    enrollment_status = serializers.CharField()


class AcceptancePaymentCompleteResponseSerializer(serializers.Serializer):
    payment_reference = serializers.CharField()
    status = serializers.CharField()
    enrollment_status = serializers.CharField(allow_null=True)


class PaymentConflictResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    reason = serializers.CharField()


class CheckoutResponseSerializer(serializers.Serializer):
    payment_reference = serializers.CharField()
    status = serializers.CharField()
    gateway_url = serializers.URLField()
    fields = serializers.DictField(child=serializers.CharField())
    course = CourseIdentitySerializer()


class PaymentStatusResponseSerializer(serializers.Serializer):
    payment_reference = serializers.CharField()
    status = serializers.CharField()
    course_slug = serializers.SlugField()
    course_title = serializers.CharField()
    processing = serializers.BooleanField()
    needs_review = serializers.BooleanField()
    refunded_amount = serializers.DecimalField(max_digits=10, decimal_places=2, allow_null=True)
    paid_at = serializers.DateTimeField(allow_null=True)
    enrollment_status = serializers.CharField(allow_null=True)


class PayFastITNRequestSerializer(serializers.Serializer):
    merchant_id = serializers.CharField(required=False)
    m_payment_id = serializers.CharField(required=False)
    pf_payment_id = serializers.CharField(required=False)
    payment_status = serializers.CharField(required=False)
    amount_gross = serializers.CharField(required=False)
    custom_str1 = serializers.CharField(required=False, allow_blank=True)
    custom_str2 = serializers.CharField(required=False, allow_blank=True)
    signature = serializers.CharField(required=False)


class PayFastITNStatusSerializer(serializers.Serializer):
    status = serializers.CharField()


class ErrorDetailSerializer(serializers.Serializer):
    detail = serializers.CharField()
