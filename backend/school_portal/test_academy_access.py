from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from content.models import Course, CourseCategory, CourseModule, Enrollment, Lesson, StudentRecord, VideoAsset

from .billing import issue_invoice, record_payfast
from .learner_views import BACKEND
from .models import ActivityEvent, GradeLevel, Institution, LearnerEnrollment, SchoolCourseGrant, UploadJob

EXAMPLE_KEY = "academy-media/videos/5782f36a21b44a91a89e4d2a663a4dd1.mp4"
OWNER = "123456789012"
PASSWORD = "Synthetic-school-seat-passphrase-38"
ASCII_MEDIA = b"0123456789abcdef"


def synthetic_course(slug="school-qa-algebra", *, included=True, media_key=EXAMPLE_KEY):
    category, _ = CourseCategory.objects.get_or_create(slug="school-qa-math", defaults={"name": "Test Mathematics"})
    course = Course.objects.create(
        category=category,
        title="Synthetic Academy Algebra",
        description="Test course",
        slug=slug,
        status=Course.Status.PUBLISHED,
        price=Decimal("80.00"),
    )
    if included:
        SchoolCourseGrant.objects.create(course=course, enabled=True)
    module = CourseModule.objects.create(course=course, title="Synthetic module", is_published=True)
    video = VideoAsset.objects.create(
        title="Synthetic private video",
        provider=VideoAsset.Provider.S3,
        source_file=media_key,
        is_published=True,
    )
    lesson = Lesson.objects.create(
        module=module,
        title="Synthetic Academy lesson",
        slug="school-qa-lesson",
        is_published=True,
        lesson_body="A synthetic private lesson only available to a paid school seat.",
        video=video,
    )
    return course, lesson


def fake_media_client(payload=ASCII_MEDIA):
    sdk = Mock()
    sdk.head_object.return_value = {
        "ContentLength": len(payload),
        "ETag": '"5cf51"',
        "ServerSideEncryption": "aws:kms",
    }

    def get_object(**kwargs):
        first, last = 0, len(payload) - 1
        if "Range" in kwargs:
            first, last = map(int, kwargs["Range"].removeprefix("bytes=").split("-"))
        data = payload[first : last + 1]
        return {
            "ContentLength": len(data),
            "ContentRange": f"bytes {first}-{last}/{len(payload)}",
            "Body": BytesIO(data),
        }

    sdk.get_object.side_effect = get_object
    return sdk


@override_settings(
    SCHOOLS_PORTAL_ENABLED=True,
    SCHOOLS_DEPLOYMENT_ENV="staging",
    SCHOOLS_SETUP_LINKS_ENABLED=True,
    SCHOOLS_ACADEMY_ENABLED=True,
    SCHOOLS_ACADEMY_SYNTHETIC_ONLY=True,
    SCHOOLS_ACADEMY_VIDEO_REGION="eu-north-1",
    SCHOOLS_ACADEMY_VIDEO_BUCKET="school-test-media",
    SCHOOLS_ACADEMY_VIDEO_OWNER=OWNER,
    SCHOOLS_ACTIVITY_ENABLED=True,
    SCHOOLS_SYNTHETIC_ACTIVITY_ONLY=True,
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "school-academy-tests"},
        "public_content": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "school-academy-public",
        },
    },
)
class SchoolAcademyTests(TestCase):
    def setUp(self):
        model = get_user_model()
        now = timezone.now()
        office = model.objects.create_user(username="school-qa-office", email="office@example.test")
        self.user = model.objects.create_user(
            username="school-qa-learner",
            email="learner@example.test",
            password=PASSWORD,
            is_active=False,
        )
        self.school = Institution.objects.create(
            name="Synthetic School",
            identifier="123450007",
            sector="CET",
            exam_body="CET",
            province="GP",
            admin_name="Synthetic office",
            admin_email=office.email,
            admin_cell="+27000000000",
            approved_at=now,
            exam_body_verified_at=now,
        )
        job = UploadJob.objects.create(
            school=self.school,
            uploaded_by=office,
            confirmed_by=office,
            confirmed_at=now,
            consent_at=now,
            consent_version="test-consent",
            original_filename="synthetic.xlsx",
            status=UploadJob.Status.SUCCEEDED,
            sha256="f" * 64,
        )
        self.learner = LearnerEnrollment.objects.create(
            school=self.school,
            upload=job,
            grade=GradeLevel.objects.filter(exam_body="CET").first(),
            account=self.user,
            first_name="Synthetic",
            last_name="Learner",
            date_of_birth="2000-01-01",
            learner_email=self.user.email,
            adult_consent_at=now,
            adult_consent_version="fixture",
            minor_on_upload=False,
        )
        self.course, self.lesson = synthetic_course()
        self.other_course, self.other_lesson = synthetic_course("school-qa-excluded", included=False)
        self.invoice = issue_invoice(self.school)
        self.library = reverse("school_portal:academy-library")
        self.lesson_route = reverse("school_portal:academy-lesson", args=(self.course.pk, self.lesson.pk))
        self.video_route = reverse("school_portal:academy-video", args=(self.course.pk, self.lesson.pk))

    def settle(self):
        return record_payfast(
            payload={
                "payment_status": "COMPLETE",
                "custom_str1": "amaris-school-v1",
                "amount_gross": str(self.invoice.total),
                "m_payment_id": str(self.invoice.pk),
                "pf_payment_id": "synthetic-school-library-settlement",
            },
            verify=Mock(return_value=True),
        )

    def login(self):
        self.assertEqual(
            self.client.post(
                reverse("school_portal:learner-login"), {"username": self.user.email, "password": PASSWORD}, secure=True
            ).status_code,
            302,
        )

    def test_paid_school_seat_can_open_only_included_courses_and_stream_private_media(self):
        self.assertEqual(self.client.get(self.library, secure=True).status_code, 404)
        self.settle()
        self.login()
        catalog = self.client.get(self.library, secure=True)
        self.assertContains(catalog, reverse("school_portal:academy-course", args=(self.course.pk,)))
        self.assertNotContains(catalog, reverse("school_portal:academy-course", args=(self.other_course.pk,)))
        self.assertEqual(
            self.client.get(
                reverse("school_portal:academy-lesson", args=(self.course.pk, self.other_lesson.pk)), secure=True
            ).status_code,
            404,
        )
        lesson = self.client.get(self.lesson_route, secure=True)
        self.assertContains(lesson, self.video_route)
        self.assertNotContains(lesson, EXAMPLE_KEY)
        self.assertTrue(ActivityEvent.objects.filter(user=self.user, event_type="lesson_opened").exists())
        sdk = fake_media_client()
        with patch("school_portal.school_academy_media._client", return_value=sdk):
            video = self.client.get(self.video_route, secure=True, HTTP_RANGE="bytes=3-6")
            self.assertEqual(video.status_code, 206)
            self.assertEqual(video["Content-Range"], "bytes 3-6/16")
            self.assertIn("no-store", video["Cache-Control"])
            self.assertEqual(video["Cross-Origin-Resource-Policy"], "same-origin")
            self.assertEqual(b"".join(video.streaming_content), b"3456")
            sdk.get_object.assert_called_once_with(
                Bucket="school-test-media",
                Key=EXAMPLE_KEY,
                ExpectedBucketOwner=OWNER,
                IfMatch='"5cf51"',
                Range="bytes=3-6",
            )
        self.assertTrue(ActivityEvent.objects.filter(user=self.user, event_type="video_requested").exists())
        self.assertFalse(ActivityEvent.objects.filter(event_type="video_watched").exists())
        self.assertFalse(StudentRecord.objects.filter(email=self.user.email).exists())
        self.assertFalse(Enrollment.objects.exists())

    @override_settings(SCHOOLS_LEARNER_PAYMENT_GATE=False)
    def test_course_entitlement_still_requires_settlement_and_excludes_ordinary_accounts(self):
        self.login()
        with patch("school_portal.school_academy_media._client") as sdk:
            self.assertEqual(self.client.get(self.video_route, secure=True).status_code, 404)
            sdk.assert_not_called()
        self.settle()
        non_school = get_user_model().objects.create_user(username="ordinary-student")
        other = Client()
        other.force_login(non_school)
        self.assertEqual(other.get(self.library, secure=True).status_code, 404)

    def test_revocation_and_invalid_ranges_do_not_release_video_bytes(self):
        self.settle()
        self.login()
        sdk = fake_media_client()
        with patch("school_portal.school_academy_media._client", return_value=sdk):
            invalid = self.client.get(self.video_route, secure=True, HTTP_RANGE="bytes=0-1,5-9")
            self.assertEqual(invalid.status_code, 416)
            sdk.get_object.assert_not_called()
        SchoolCourseGrant.objects.filter(course=self.course).update(enabled=False)
        with patch("school_portal.school_academy_media._client") as sdk:
            self.assertEqual(self.client.get(self.video_route, secure=True).status_code, 404)
            sdk.assert_not_called()

    def test_expiry_unpublished_video_and_untrusted_path_fail_closed(self):
        self.settle()
        self.login()
        v = self.lesson.video
        with patch("school_portal.school_academy_media._client") as sdk:
            VideoAsset.objects.filter(pk=v.pk).update(source_file="outside-bucket/other.mp4")
            self.assertEqual(self.client.get(self.video_route, secure=True).status_code, 404)
            VideoAsset.objects.filter(pk=v.pk).update(
                source_file=EXAMPLE_KEY, publish_at=timezone.now() + timedelta(days=1)
            )
            self.assertEqual(self.client.get(self.video_route, secure=True).status_code, 404)
            sdk.assert_not_called()
        self.invoice.__class__.objects.filter(pk=self.invoice.pk).update(
            coverage_until=timezone.now() - timedelta(days=1)
        )
        self.assertEqual(self.client.get(self.library, secure=True).status_code, 404)
        self.assertEqual(self.client.get(self.video_route, secure=True).status_code, 404)

    def test_same_learner_under_wrong_session_backend_cannot_open_library(self):
        self.settle()
        self.client.force_login(self.user, backend=BACKEND)
        self.assertEqual(self.client.get(self.library, secure=True).status_code, 200)
        session = self.client.session
        session["_auth_user_backend"] = "django.contrib.auth.backends.ModelBackend"
        session.save()
        self.assertEqual(self.client.get(self.library, secure=True).status_code, 404)
