import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .churn_models import ChurnAssessment, ChurnSnapshot
from .models import (
    Course,
    CourseCategory,
    LiveClassBooking,
    Payment,
    StudentRecord,
    TutorAvailabilitySlot,
    VideoRequest,
)
from .services.churn import refresh_churn_snapshot
from .tutor_academic_models import TutorAcademicRecord
from .tutor_finance_models import TutorContract, TutorEarning
from .tutor_personnel_models import TutorPersonnelRecord
from .tutor_views import TUTOR_GROUP


class ChurnDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.now = timezone.now().replace(hour=2, minute=0, second=0, microsecond=0)
        older = cls.now - timedelta(days=90)
        users = get_user_model().objects
        cls.admin = users.create_superuser("churn-superuser", date_joined=older)
        cls.staff = users.create_user("churn-staff", is_staff=True, date_joined=older)
        cls.tutor = users.create_user("fixture-teacher", first_name="Fixture Tutor", date_joined=older)
        cls.tutor.groups.add(Group.objects.get_or_create(name=TUTOR_GROUP)[0])
        cls.student, cls.prospect = [
            StudentRecord.objects.create(
                supabase_user_id=uuid.uuid4(), email=f"{name}@example.test", first_name=name.title()
            )
            for name in ("learner", "prospect")
        ]
        StudentRecord.objects.update(created_at=older)
        cls.category = CourseCategory.objects.create(name="Maths", slug="maths")
        cls.course = Course.objects.create(category=cls.category, title="Algebra", slug="algebra", price=250)

    def payment(self, reference, student, status, days_ago=1, **fields):
        when = self.now - timedelta(days=days_ago)
        payment = Payment.objects.create(
            reference=reference,
            student=student,
            course=self.course,
            provider="payfast",
            amount=250,
            status=status,
            **fields,
        )
        Payment.objects.filter(pk=payment.pk).update(created_at=when, updated_at=when)
        return payment

    def booking(self, days_ago):
        starts_at = self.now - timedelta(days=days_ago)
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=1),
        )
        verified = starts_at - timedelta(days=1)
        return LiveClassBooking.objects.create(
            slot=slot,
            student=self.student,
            reference=f"churn-{days_ago}",
            idempotency_key=f"test-{days_ago}",
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Algebra",
            amount=250,
            paid_at=verified,
            gateway_verified_at=verified,
            status=LiveClassBooking.Status.COMPLETED,
        )

    def test_verified_student_is_flagged_and_unpaid_prospect_is_excluded(self):
        self.payment("not-verified", self.prospect, Payment.Status.PAID)
        request = VideoRequest.objects.create(
            reference="late",
            idempotency_key="late",
            student=self.student,
            assigned_tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Limits",
            request_type=VideoRequest.RequestType.CHAPTER_TOPIC,
            amount=450,
            paid_at=self.now - timedelta(days=9),
            gateway_verified_at=self.now - timedelta(days=9),
            status=VideoRequest.Status.QUEUED,
        )
        for days in (2, 3):
            TutorAcademicRecord.objects.create(
                booking=self.booking(days),
                recorded_by=self.tutor,
                attendance=TutorAcademicRecord.Attendance.MISSED,
            )
        snapshot, _ = refresh_churn_snapshot(self.now)
        (assessment,) = snapshot.assessments.filter(student__isnull=False)
        self.assertEqual(assessment.student, self.student)
        self.assertEqual(set(assessment.signals), {"missed", "video"})
        self.assertEqual(assessment.band, ChurnAssessment.Band.HIGH)

        VideoRequest.objects.filter(pk=request.pk).update(status=VideoRequest.Status.READY, video_ready_at=self.now)
        TutorAcademicRecord.objects.update(zoom_joined_at=self.now - timedelta(days=2))
        latest, _ = refresh_churn_snapshot(self.now + timedelta(hours=6))
        self.assertEqual(latest.assessments.get(student=self.student).band, ChurnAssessment.Band.CLEAR)

    def test_later_verified_checkout_clears_friction(self):
        self.payment("failed", self.student, Payment.Status.FAILED, days_ago=6)
        old = self.now - timedelta(days=60)
        self.payment("prior", self.student, Payment.Status.PAID, days_ago=60, paid_at=old, gateway_verified_at=old)
        snapshot, _ = refresh_churn_snapshot(self.now)
        self.assertEqual(set(snapshot.assessments.get(student=self.student).signals), {"inactive", "checkout"})

        paid = self.now - timedelta(days=1)
        self.payment("recovered", self.student, Payment.Status.PAID, paid_at=paid, gateway_verified_at=paid)
        updated, _ = refresh_churn_snapshot(self.now + timedelta(hours=6))
        self.assertEqual(updated.assessments.get(student=self.student).signals, [])

    def test_approved_leave_excludes_inactivity_but_payout_and_notice_remain_visible(self):
        self.booking(60)
        contract = TutorContract.objects.create(
            tutor=self.tutor, service=TutorContract.Service.LIVE_CLASS, tutor_percent=30, contract_reference="fixture"
        )
        TutorEarning.objects.create(
            tutor=self.tutor,
            contract=contract,
            service=contract.service,
            state=TutorEarning.State.READY,
            source_reference="fixture",
            gross=250,
            tutor_percent=30,
            tutor_amount=75,
            academy_amount=175,
            payment_verified_at=self.now - timedelta(days=20),
            eligible_at=self.now - timedelta(days=15),
        )
        before, _ = refresh_churn_snapshot(self.now)
        self.assertEqual(set(before.assessments.get(tutor=self.tutor).signals), {"inactive", "availability", "payout"})
        today = timezone.localdate(self.now)
        TutorPersonnelRecord.objects.create(
            tutor=self.tutor,
            kind=TutorPersonnelRecord.Kind.LEAVE,
            status=TutorPersonnelRecord.Status.APPROVED,
            start_date=today,
            end_date=today + timedelta(days=21),
            created_at=self.now,
        )
        TutorPersonnelRecord.objects.create(
            tutor=self.tutor,
            kind=TutorPersonnelRecord.Kind.RESIGNATION,
            status=TutorPersonnelRecord.Status.SUBMITTED,
            created_at=self.now,
        )
        after, _ = refresh_churn_snapshot(self.now + timedelta(hours=6))
        assessment = after.assessments.get(tutor=self.tutor)
        self.assertEqual(assessment.score, 100)
        self.assertEqual(set(assessment.signals), {"payout", "resignation"})

    def test_admin_pages_restrict_access_and_show_correct_cohort(self):
        self.booking(60)
        refresh_churn_snapshot(self.now)
        student = reverse("admin:amaris_student_churn")
        tutor = reverse("admin:amaris_tutor_churn")
        self.assertEqual(self.client.get(student, secure=True).status_code, 302)
        self.client.force_login(self.staff)
        for url in (student, tutor):
            self.assertEqual(self.client.get(url, secure=True).status_code, 403)
        self.client.force_login(self.admin)
        response = self.client.get(student, secure=True)
        self.assertContains(response, "High-risk share over time")
        self.assertContains(response, "Learner")
        self.assertNotContains(response, "learner@example.test")
        self.assertNotContains(response, "Fixture Tutor")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertContains(self.client.get(tutor, {"band": "high"}, secure=True), "Fixture Tutor")
        self.assertEqual(self.client.post(tutor, secure=True).status_code, 405)

    @override_settings(AMARIS_CHURN_REFRESH_KEY="fixture-only-airflow-churn-key-abcd")
    def test_only_private_authenticated_scheduler_can_refresh_and_retry(self):
        url = reverse("airflow-churn-refresh")
        key = "fixture-only-airflow-churn-key-abcd"
        self.assertEqual(self.client.get(url, secure=True).status_code, 405)
        self.assertEqual(self.client.post(url, secure=True).status_code, 404)
        self.assertEqual(
            self.client.post(url, secure=True, REMOTE_ADDR="192.0.2.5", HTTP_X_AMARIS_CHURN_KEY=key).status_code, 404
        )
        self.assertEqual(
            self.client.post(
                url, secure=True, HTTP_X_FORWARDED_FOR="192.0.2.5", HTTP_X_AMARIS_CHURN_KEY=key
            ).status_code,
            404,
        )
        for created in (True, False):
            response = self.client.post(url, secure=True, HTTP_X_AMARIS_CHURN_KEY=key)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["created"], created)
        self.assertEqual(ChurnSnapshot.objects.count(), 1)
