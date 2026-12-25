"""Isolated tutor portal tests. No live Zoom, Supabase or PayFast requests."""

import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentAuthentication
from content.models import LiveClassBooking, StudentRecord, TutorApplication, TutorAvailabilitySlot
from content.testing import REGISTRATION


class TutorsGroupTests(TestCase):
    def test_new_database_has_an_empty_tutors_group_without_admin_permissions(self):
        group = Group.objects.get(name="Tutors")
        self.assertFalse(group.permissions.exists())
        self.assertFalse(group.user_set.exists())


class TutorSelfServiceTests(TestCase):
    def setUp(self):
        self.group = Group.objects.get_or_create(name="Tutors")[0]
        model = get_user_model()
        self.tutor = model.objects.create_user(username="tutor-a", email="tutor.a@example.test")
        self.tutor.groups.add(self.group)
        self.other_tutor = model.objects.create_user(username="tutor-b", email="tutor.b@example.test")
        self.other_tutor.groups.add(self.group)
        self.student_user = model.objects.create_user(username="student", email="student@example.test")
        self.client = APIClient()
        self.starts_at = (timezone.now() + timedelta(days=3)).replace(second=0, microsecond=0)

    def payload(self, email="tutor.a@example.test", verified=True):
        return {
            "id": str(uuid.UUID("00000000-0000-4000-8000-000000000010")),
            "email": email,
            "email_confirmed_at": "2026-10-01T12:00:00Z" if verified else None,
        }

    def request(self, method, route, *, data=None, email="tutor.a@example.test", verified=True):
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=self.payload(email, verified)):
            return getattr(self.client, method)(
                route,
                data=data,
                format="json",
                HTTP_AUTHORIZATION="Bearer synthetic-unit-test-token",
                secure=True,
            )

    def slot_data(self, *, hours=2, starts_at=None):
        return {
            "programme": "caps",
            "subject": "mathematics",
            "level": "Grade 12",
            "starts_at": (starts_at or self.starts_at).isoformat(),
            "duration_hours": hours,
            "zoom_join_url": "https://zoom.us/j/123456789",
            "is_active": True,
        }

    def create(self, *, hours=2, starts_at=None, email="tutor.a@example.test"):
        return self.request(
            "post", reverse("tutor-slot-create"), data=self.slot_data(hours=hours, starts_at=starts_at), email=email
        )

    def test_requires_verified_supabase_account_and_explicit_tutors_group(self):
        result = self.client.get(reverse("tutor-dashboard"), secure=True)
        self.assertEqual(result.status_code, 401)
        unverified = self.request("get", reverse("tutor-dashboard"), verified=False)
        self.assertEqual(unverified.status_code, 401)
        student = self.request("get", reverse("tutor-dashboard"), email="student@example.test")
        self.assertEqual(student.status_code, 401)
        # Django superusers do not automatically become tutors without approval.
        admin = get_user_model().objects.create_superuser(
            username="root", email="root@example.test", password="synthetic-test-only-password"
        )
        self.assertTrue(admin.is_superuser)
        root = self.request("get", reverse("tutor-dashboard"), email="root@example.test")
        self.assertEqual(root.status_code, 401)
        allowed = self.request("get", reverse("tutor-dashboard"))
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.data["tutor"]["email"], self.tutor.email)
        self.assertEqual(StudentRecord.objects.count(), 0)

    def test_phone_comes_only_from_the_verified_tutor_application(self):
        route = reverse("tutor-dashboard")
        self.assertEqual(self.request("get", route).data["tutor"]["cell"], "")
        application = TutorApplication.objects.create(
            supabase_user_id=self.payload()["id"],
            email=self.tutor.email,
            full_name="Tutor A",
            phone="+27820000001",
        )
        own = self.request("get", route)
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.data["tutor"]["cell"], "+27820000001")
        self.assertIn("no-store", own["Cache-Control"])
        self.assertIn("Authorization", own["Vary"])
        # A different verified tutor must not see the phone, even when the
        # test token has the same subject identifier.
        other = self.request("get", route, email=self.other_tutor.email)
        self.assertEqual(other.data["tutor"]["cell"], "")
        application.supabase_user_id = uuid.uuid4()
        application.save(update_fields=["supabase_user_id"])
        self.assertEqual(self.request("get", route).data["tutor"]["cell"], "")

    def test_ambiguous_approved_email_is_denied(self):
        duplicate = get_user_model().objects.create_user(username="duplicate", email=self.tutor.email)
        duplicate.groups.add(self.group)
        response = self.request("get", reverse("tutor-dashboard"))
        self.assertEqual(response.status_code, 401)

    def test_one_two_and_three_hours_have_correct_prices(self):
        for hours in (1, 2, 3):
            with self.subTest(hours=hours):
                result = self.create(hours=hours, starts_at=self.starts_at + timedelta(days=hours))
                self.assertEqual(result.status_code, 201, result.data)
                self.assertEqual(result.data["duration_hours"], hours)
                self.assertEqual(result.data["price"], f"{hours * 250:.2f}")
                stored = TutorAvailabilitySlot.objects.get(pk=result.data["id"])
                self.assertEqual(stored.ends_at - stored.starts_at, timedelta(hours=hours))
        public = self.client.get(reverse("live-class-slots"), secure=True).json()
        self.assertEqual(sorted(item["price"] for item in public), ["250.00", "500.00", "750.00"])
        self.assertTrue(all("zoom_join_url" not in item for item in public))

    def test_tutor_can_edit_and_deactivate_only_own_unbooked_slots(self):
        created = self.create()
        self.assertEqual(created.status_code, 201)
        url = reverse("tutor-slot-update", args=[created.data["id"]])
        other = self.request("patch", url, data={"duration_hours": 3}, email="tutor.b@example.test")
        self.assertEqual(other.status_code, 404)
        # A malicious tutor_id value must not reassign the owner's slot.
        modified = self.request("patch", url, data={"duration_hours": 3, "tutor_id": self.other_tutor.id})
        self.assertEqual(modified.status_code, 200, modified.data)
        self.assertEqual(modified.data["price"], "750.00")
        slot = TutorAvailabilitySlot.objects.get(pk=created.data["id"])
        self.assertEqual(slot.tutor_id, self.tutor.pk)
        inactive = self.request("patch", url, data={"is_active": False})
        self.assertEqual(inactive.status_code, 200, inactive.data)
        self.assertFalse(inactive.data["is_active"])

    def test_reject_invalid_hours_overlap_and_past_start(self):
        for hours in (0, 25, -1, 1.5):
            with self.subTest(hours=hours):
                result = self.create(hours=hours)
                self.assertEqual(result.status_code, 400)
        past = self.create(starts_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(past.status_code, 400)
        first = self.create(hours=3)
        self.assertEqual(first.status_code, 201, first.data)
        overlap = self.create(hours=1, starts_at=self.starts_at + timedelta(hours=2))
        self.assertEqual(overlap.status_code, 400)
        adjoining = self.create(hours=1, starts_at=self.starts_at + timedelta(hours=3))
        self.assertEqual(adjoining.status_code, 201, adjoining.data)

    def test_reserved_booking_cannot_be_modified_or_disabled_and_private_details_are_hidden(self):
        slot_result = self.create(hours=3)
        slot = TutorAvailabilitySlot.objects.get(pk=slot_result.data["id"])
        student = StudentRecord.objects.create(
            supabase_user_id=uuid.UUID("00000000-0000-4000-8000-000000000301"),
            first_name="Private",
            last_name="Student",
            email="private.student@example.test",
        )
        booking = LiveClassBooking.objects.create(
            reference="LCB-tutor-dashboard-1",
            idempotency_key="tutor-dashboard-reserved-1",
            student=student,
            slot=slot,
            programme=slot.programme,
            subject=slot.subject,
            level=slot.level,
            topic="Functions",
            amount=Decimal("750.00"),
            status=LiveClassBooking.Status.PENDING_PAYMENT,
        )
        data = self.request("get", reverse("tutor-dashboard")).data
        self.assertEqual(len(data["bookings"]), 1)
        self.assertFalse(data["bookings"][0]["student_email"])
        self.assertFalse(data["bookings"][0]["zoom_join_url"])
        self.assertEqual(data["bookings"][0]["amount"], "750.00")
        patch_url = reverse("tutor-slot-update", args=[slot.id])
        refused = self.request("patch", patch_url, data={"is_active": False})
        self.assertEqual(refused.status_code, 400)
        refused = self.request("patch", patch_url, data={"duration_hours": 2})
        self.assertEqual(refused.status_code, 400)
        booking.status = LiveClassBooking.Status.CONFIRMED
        booking.save(update_fields=["status"])
        unverified = self.request("get", reverse("tutor-dashboard")).data["bookings"][0]
        self.assertFalse(unverified["student_email"])
        self.assertFalse(unverified["zoom_join_url"])
        booking.gateway_verified_at = timezone.now()
        booking.save(update_fields=["gateway_verified_at"])
        confirmed = self.request("get", reverse("tutor-dashboard")).data
        self.assertEqual(confirmed["bookings"][0]["student_email"], student.email)
        self.assertEqual(confirmed["bookings"][0]["student_name"], "Private Student")
        other = self.request("get", reverse("tutor-dashboard"), email="tutor.b@example.test").data
        self.assertEqual(other["slots"], [])
        self.assertEqual(other["bookings"], [])

    def test_fake_github_acceptance_header_never_approves_tutor(self):
        self.client.credentials(
            HTTP_AUTHORIZATION="Bearer forged-token",
            HTTP_X_AMARIS_ACCEPTANCE="github-actions",
        )
        # Tutor auth never interprets GitHub acceptance bypass headers.
        with patch.object(
            SupabaseStudentAuthentication, "_validate_token", return_value=self.payload("student@example.test")
        ):
            response = self.client.get(reverse("tutor-dashboard"), secure=True)
        self.assertEqual(response.status_code, 401)

    def test_analytics_counts_full_history_and_isolates_tutors(self):
        from content.tutor_finance_models import TutorContract, TutorEarning

        now = timezone.now()
        student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="history@example.test",
        )
        contract = TutorContract.objects.create(
            tutor=self.tutor,
            service=TutorContract.Service.LIVE_CLASS,
            tutor_percent=Decimal("40"),
            contract_reference="history-test",
        )
        starts = now - timedelta(days=2)
        for index in range(125):
            start = starts - timedelta(hours=3 * index)
            slot = TutorAvailabilitySlot.objects.create(
                tutor=self.tutor,
                programme="caps",
                subject="mathematics",
                level="Grade 12",
                starts_at=start,
                ends_at=start + timedelta(hours=2),
                zoom_join_url="https://zoom.example.test/j/123456789",
            )
            booking = LiveClassBooking.objects.create(
                reference=f"history-{index}",
                idempotency_key=f"history-{index}",
                student=student,
                slot=slot,
                programme=slot.programme,
                subject=slot.subject,
                level=slot.level,
                topic="Functions",
                amount=Decimal("500"),
                status=LiveClassBooking.Status.COMPLETED,
                gateway_verified_at=start,
            )
            TutorEarning.objects.create(
                tutor=self.tutor,
                contract=contract,
                service=contract.service,
                source_reference=booking.reference,
                service_label="Class",
                gross=Decimal("500"),
                tutor_percent=Decimal("40"),
                tutor_amount=Decimal("200"),
                academy_amount=Decimal("300"),
                payment_verified_at=start,
                state=TutorEarning.State.READY,
            )
        # Reversed ledger entries must not inflate earnings.
        TutorEarning.objects.filter(source_reference="history-0").update(state=TutorEarning.State.REVERSED)
        # Older than the graph window, but still part of all-time activity.
        old = now - timedelta(days=400)
        TutorAvailabilitySlot.objects.create(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=old,
            ends_at=old + timedelta(hours=1),
            is_active=False,
        )
        TutorAvailabilitySlot.objects.create(
            tutor=self.other_tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=starts,
            ends_at=starts + timedelta(hours=1),
            is_active=False,
        )
        response = self.request("get", reverse("tutor-dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(len(response.data["slots"]), 120)
        self.assertEqual(len(response.data["bookings"]), 120)
        analytics = response.data["analytics"]
        self.assertEqual(
            analytics["totals"],
            {
                "slots": 126,
                "bookings": 125,
                "completed_bookings": 125,
                "students": 1,
                "completed_sessions": 125,
                "scheduled_teaching_hours": 250.0,
                "earnings": "24800.00",
            },
        )
        self.assertEqual(len(analytics["monthly"]), 12)
        self.assertEqual(sum(row["slots"] for row in analytics["monthly"]), 125)
        self.assertEqual(sum(row["bookings"] for row in analytics["monthly"]), 125)
        self.assertEqual(sum(row["completed_sessions"] for row in analytics["monthly"]), 125)
        self.assertEqual(sum(row["scheduled_teaching_hours"] for row in analytics["monthly"]), 250.0)
        self.assertEqual(sum(Decimal(row["earnings"]) for row in analytics["monthly"]), Decimal("24800"))
        activity = response.data["teaching_activity"]
        self.assertEqual(activity["sessions"], 125)
        self.assertEqual(activity["active_students"], 1)
        self.assertEqual(activity["hours"], 250.0)
        self.assertEqual(len(activity["weekly"]), 8)
        self.assertEqual(sum(row["sessions"] for row in activity["weekly"]), 125)
        self.assertEqual(activity["topics"], [{"topic": "Functions", "sessions": 125, "hours": 250.0}])
        self.assertEqual(activity["student_rows"], 1)
        self.assertEqual(activity["students"][0]["sessions"], 125)
        other = self.request("get", reverse("tutor-dashboard"), email=self.other_tutor.email)
        self.assertEqual(other.data["teaching_activity"]["sessions"], 0)
        self.assertEqual(other.data["teaching_activity"]["students"], [])
        self.assertEqual(other.data["analytics"]["totals"]["slots"], 1)
        self.assertEqual(other.data["analytics"]["totals"]["bookings"], 0)
        self.assertEqual(other.data["analytics"]["totals"]["earnings"], "0.00")
        self.assertTrue(all(row["earnings"] == "0.00" for row in other.data["analytics"]["monthly"]))

    def test_academic_records_require_owned_verified_ended_booking(self):
        now = timezone.now()
        start = now - timedelta(hours=4)
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            zoom_join_url="https://zoom.example.test/j/1",
        )
        student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="academic@example.test",
            first_name="Test",
            last_name="Student",
        )
        booking = LiveClassBooking.objects.create(
            reference="academic-test",
            idempotency_key="academic-test",
            student=student,
            slot=slot,
            programme=slot.programme,
            subject=slot.subject,
            level=slot.level,
            topic="Algebra",
            amount=Decimal("250"),
            status=LiveClassBooking.Status.CONFIRMED,
        )
        route = reverse("tutor-academic-booking", args=[booking.reference])
        payload = {"attendance": "attended", "homework": "submitted", "score": 0}
        self.assertEqual(self.request("patch", route, data=payload).status_code, 404)
        booking.gateway_verified_at = start
        booking.save(update_fields=["gateway_verified_at"])
        self.assertEqual(self.request("patch", route, data=payload, email=self.other_tutor.email).status_code, 404)
        self.assertEqual(self.request("patch", route, data={**payload, "score": 101}).status_code, 400)
        self.assertEqual(self.request("patch", route, data=payload).status_code, 200)
        activity = self.request("get", reverse("tutor-dashboard")).data["academic_activity"]
        self.assertEqual(activity["totals"]["average_score"], 0)
        self.assertEqual(activity["totals"]["attendance_rate"], 100)
        self.assertEqual(activity["totals"]["homework_completion"], 100)
        self.assertEqual(activity["students"][0]["average_score"], 0)
        self.assertIsNone(activity["students"][0]["change"])
        booking.refresh_from_db()
        self.assertEqual(booking.status, LiveClassBooking.Status.CONFIRMED)
        other = self.request("get", reverse("tutor-dashboard"), email=self.other_tutor.email).data["academic_activity"]
        self.assertIsNone(other["totals"]["average_score"])
        self.assertIsNone(other["totals"]["attendance_rate"])
        self.assertEqual(other["topics"], [])
        self.assertEqual(other["students"], [])

    def test_homework_upload_and_zoom_join_are_private_and_idempotent(self):
        import hashlib
        import hmac
        import json
        import tempfile
        import time

        from django.core.files.storage import FileSystemStorage

        from content.tutor_academic_models import TutorAcademicRecord

        now = timezone.now()
        start = now - timedelta(hours=3)
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            zoom_join_url="https://us02web.zoom.us/j/12345678901",
        )
        student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="homework@example.test",
            first_name="Test",
            last_name="Student",
        )
        booking = LiveClassBooking.objects.create(
            reference="homework-test",
            idempotency_key="homework-test",
            student=student,
            slot=slot,
            programme=slot.programme,
            subject=slot.subject,
            level=slot.level,
            topic="Algebra",
            amount=Decimal("250"),
            status=LiveClassBooking.Status.CONFIRMED,
            gateway_verified_at=start,
        )
        academic_route = reverse("tutor-academic-booking", args=[booking.reference])
        self.assertEqual(
            self.request(
                "patch", academic_route, data={"attendance": "", "homework": "assigned", "score": None}
            ).status_code,
            200,
        )
        route = reverse("student-homework", args=[booking.reference])
        download = reverse("tutor-homework", args=[booking.reference])
        principal = {"id": str(student.supabase_user_id), "email": student.email, "email_confirmed_at": now.isoformat()}
        field = TutorAcademicRecord._meta.get_field("homework_file")
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as backup_dir:
            primary = FileSystemStorage(location=directory)
            secondary = FileSystemStorage(location=backup_dir)
            self._check_homework_storage_roundtrip(
                field,
                primary,
                secondary,
                booking,
                student,
                principal,
                route,
                download,
            )
        event = {
            "event": "meeting.participant_joined",
            "payload": {
                "account_id": "academy",
                "object": {
                    "id": 12345678901,
                    "participant": {"email": student.email, "join_time": (start + timedelta(minutes=5)).isoformat()},
                },
            },
        }
        raw = json.dumps(event).encode()
        stamp = str(int(time.time()))
        signature = (
            "v0=" + hmac.new(b"unit-test-secret", b"v0:" + stamp.encode() + b":" + raw, hashlib.sha256).hexdigest()
        )
        webhook = reverse("zoom-attendance-webhook")
        with patch.dict(
            "os.environ",
            {"ZOOM_ATTENDANCE_WEBHOOK_SECRET": "unit-test-secret", "ZOOM_ATTENDANCE_ACCOUNT_ID": "academy"},
        ):
            self.assertEqual(
                self.client.post(
                    webhook,
                    raw,
                    content_type="application/json",
                    HTTP_X_ZM_REQUEST_TIMESTAMP=stamp,
                    HTTP_X_ZM_SIGNATURE="bad",
                    secure=True,
                ).status_code,
                403,
            )
            for _ in range(2):
                self.assertEqual(
                    self.client.post(
                        webhook,
                        raw,
                        content_type="application/json",
                        HTTP_X_ZM_REQUEST_TIMESTAMP=stamp,
                        HTTP_X_ZM_SIGNATURE=signature,
                        secure=True,
                    ).status_code,
                    204,
                )
        record = TutorAcademicRecord.objects.get(booking=booking)
        self.assertEqual(record.attendance, "attended")
        self.assertEqual(record.homework, "submitted")
        self.assertIsNotNone(record.zoom_joined_at)
        self.assertEqual(TutorAcademicRecord.objects.filter(booking=booking).count(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, LiveClassBooking.Status.CONFIRMED)

    def _check_homework_storage_roundtrip(
        self, field, primary, secondary, booking, student, principal, route, download
    ):
        import hashlib

        from django.core.files.base import ContentFile
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.core.signals import request_finished
        from django.db import close_old_connections

        from content.services.homework_storage import homework_download, replicate_one
        from content.tutor_academic_models import TutorAcademicRecord

        with (
            patch.object(field, "storage", primary),
            patch("content.services.homework_storage.storages", {"homework_secondary": secondary}),
        ):
            with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=principal):
                auth = {"HTTP_AUTHORIZATION": "Bearer unit-test", "secure": True}
                self.assertEqual(self.client.get(route, **auth).status_code, 200)
                with patch.object(primary, "_save", side_effect=OSError("S3 unavailable")):
                    failed = self.client.post(
                        route,
                        {"file": SimpleUploadedFile("homework.txt", b"Algebra solution")},
                        format="multipart",
                        **auth,
                    )
                    self.assertEqual(failed.status_code, 503)
                self.assertFalse(TutorAcademicRecord.objects.get(booking=booking).homework_file)
                response = self.client.post(
                    route, {"file": SimpleUploadedFile("homework.txt", b"Algebra solution")}, format="multipart", **auth
                )
                self.assertEqual(response.status_code, 201, response.data)
                self.assertTrue(response.data["submitted"])
                self.assertEqual(
                    self.client.post(
                        route, {"file": SimpleUploadedFile("duplicate.txt", b"Duplicate")}, format="multipart", **auth
                    ).status_code,
                    409,
                )
            record = TutorAcademicRecord.objects.get(booking=booking)
            key = record.homework_file.name
            self.assertEqual(record.homework_sha256, hashlib.sha256(b"Algebra solution").hexdigest())
            self.assertIsNotNone(record.homework_primary_at)
            self.assertIsNone(record.homework_backup_at)
            self.assertTrue(primary.exists(key))
            self.assertFalse(secondary.exists(key))
            with patch.object(secondary, "_save", side_effect=OSError("Secondary unavailable")):
                self.assertFalse(replicate_one(record.pk))
            record.refresh_from_db()
            self.assertEqual(record.homework_backup_attempts, 1)
            self.assertIsNone(record.homework_backup_at)
            self.assertTrue(primary.exists(key))
            TutorAcademicRecord.objects.filter(pk=record.pk).update(homework_backup_retry_at=None)
            self.assertTrue(replicate_one(record.pk))
            self.assertFalse(replicate_one(record.pk))
            record.refresh_from_db()
            self.assertIsNotNone(record.homework_backup_at)
            with secondary.open(key, "rb") as copied:
                self.assertEqual(copied.read(), b"Algebra solution")
            with patch.object(primary, "_open", side_effect=OSError("Primary unavailable")):
                self.assertEqual(homework_download(record).read(), b"Algebra solution")
            unrelated = {
                **principal,
                "id": str(uuid.uuid4()),
                "email": "unrelated@example.test",
                "user_metadata": REGISTRATION,
            }
            with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=unrelated):
                self.assertEqual(
                    self.client.get(route, HTTP_AUTHORIZATION="Bearer unit-test", secure=True).status_code, 404
                )
            self.assertEqual(self.request("get", download, email=self.other_tutor.email).status_code, 404)
            response = self.request("get", download)
            self.assertEqual(response.status_code, 200)
            request_finished.disconnect(close_old_connections)
            try:
                self.assertEqual(b"".join(response.streaming_content), b"Algebra solution")
            finally:
                request_finished.connect(close_old_connections)
            # Existing Supabase-primary objects must be promoted without loss.
            primary.delete(key)
            TutorAcademicRecord.objects.filter(pk=record.pk).update(
                homework_primary_at=None, homework_backup_at=None, homework_sha256=""
            )
            self.assertTrue(replicate_one(record.pk))
            record.refresh_from_db()
            self.assertIsNotNone(record.homework_primary_at)
            self.assertIsNotNone(record.homework_backup_at)
            self.assertTrue(primary.exists(key))
            # Corrupt secondary content must never be returned as a fallback.
            secondary.delete(key)
            secondary.save(key, ContentFile(b"wrong contents"))
            with patch.object(primary, "_open", side_effect=OSError("Primary unavailable")):
                with self.assertRaises(OSError):
                    homework_download(record)
