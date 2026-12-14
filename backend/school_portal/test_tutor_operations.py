import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import RequestFactory, TestCase
from django.utils import timezone

from .models import ActivityEvent
from .tutor_ops_admin import TutorProfileAdmin
from .tutor_ops_models import TutorAccessEvent, TutorHours, TutorProfile, TutorSession, TutorVideo
from .tutor_ops_services import record_verified_access, video_view_count


class TutorOperationsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="tutor-test", email="fixture@example.test")
        self.user.groups.add(Group.objects.create(name="Tutors"))
        self.profile = TutorProfile.objects.create(user=self.user, name="Test", surname="Tutor",
                                                  cell="0710000000", email=self.user.email)
        self.now = timezone.now()

    def test_signed_access_replays_safely_without_storing_ip(self):
        event = ActivityEvent.objects.create(user=self.user, role="TUTOR", event_type="login",
                                             occurred_at=self.now)
        first = record_verified_access(event)
        self.assertIsNotNone(first)
        self.assertEqual(first.pk, record_verified_access(event).pk)
        self.assertEqual(TutorAccessEvent.objects.count(), 1)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.last_login_at, self.now)
        self.assertNotIn("ip_address", {f.name for f in TutorAccessEvent._meta.fields})

    def test_stable_profile_and_soft_deleted_history(self):
        opaque = self.profile.pk
        self.assertIsInstance(opaque, uuid.UUID)
        self.assertEqual(TutorProfile.objects.filter(pk=opaque).delete()[0], 1)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.pk, opaque)
        self.assertIsNotNone(self.profile.deleted_at)
        self.assertFalse(TutorProfile.objects.active().filter(pk=opaque).exists())
        with self.assertRaises(IntegrityError), transaction.atomic():
            TutorProfile.objects.create(user=self.user, name="Duplicate", surname="Tutor",
                                        cell="0710000000", email=self.user.email)

    def test_reject_bad_session_order_and_unaudited_hours(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            TutorSession.objects.create(tutor=self.profile, subject="Maths",
                                        scheduled_start=self.now, scheduled_end=self.now - timedelta(minutes=1))
        with self.assertRaises(IntegrityError), transaction.atomic():
            TutorHours.objects.create(tutor=self.profile, date=self.now.date(), minutes=30,
                                     source="manual", approval_status="approved")

    def test_no_view_count_field_and_signed_video_url_rejected(self):
        video = TutorVideo(tutor=self.profile, s3_key="https://example.test/video?signature=bad")
        with self.assertRaises(ValidationError):
            video.clean()
        self.assertEqual(video_view_count(video), 0)
        self.assertNotIn("view_count", {f.name for f in TutorVideo._meta.fields})

    def test_profile_admin_requires_mfa_and_uses_postgres_rls(self):
        from django.contrib import admin

        request = RequestFactory().get("/")
        request.user = self.user
        my_admin = TutorProfileAdmin(TutorProfile, admin.site)
        self.assertFalse(my_admin.has_view_permission(request))
        self.user.is_staff = True
        self.user.is_superuser = True
        request.user.is_verified = lambda: False
        self.assertFalse(my_admin.has_view_permission(request))
        request.user.is_verified = lambda: True
        self.assertTrue(my_admin.has_view_permission(request))
        if connection.vendor == "postgresql":
            with connection.cursor() as cur:
                cur.execute("SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(%s)",
                            [TutorProfile._meta.db_table])
                self.assertEqual(cur.fetchone(), (True,))
