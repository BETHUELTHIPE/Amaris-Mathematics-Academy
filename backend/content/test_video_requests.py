import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentPrincipal
from content.models import StudentRecord, VideoAsset, VideoRequest, VideoRequestDocument
from content.services.payments import PaymentSecurityError
from content.services.video_requests import (
    create_video_request_checkout,
    process_video_request_notification,
    video_request_queue_position,
)
from content.tasks import deliver_video_request_notifications, expire_unpaid_video_requests


class MockPayFastGateway:
    def __init__(self, result=True):
        self.result = result
        self.calls = 0

    def verify_notification(self, payload):
        self.calls += 1
        del payload
        return self.result


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="Amaris Mathematics Academy <noreply@example.test>",
)
class VideoRequestWorkflowTests(TestCase):
    def setUp(self):
        self.storage_directory = TemporaryDirectory()
        self.addCleanup(self.storage_directory.cleanup)
        self.storage_override = override_settings(
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "student_private": {
                    "BACKEND": "django.core.files.storage.FileSystemStorage",
                    "OPTIONS": {
                        "location": self.storage_directory.name,
                        "allow_overwrite": True,
                    },
                },
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
            }
        )
        self.storage_override.enable()
        self.addCleanup(self.storage_override.disable)
        self.student = StudentRecord.objects.create(
            supabase_user_id=uuid.UUID("00000000-0000-4000-8000-000000000301"),
            email="video.student@example.test",
            first_name="Video",
            last_name="Student",
        )
        self.other_student = StudentRecord.objects.create(
            supabase_user_id=uuid.UUID("00000000-0000-4000-8000-000000000302"),
            email="other.video@example.test",
            first_name="Other",
            last_name="Student",
        )

    def create_checkout(self, *, student=None, key="video-request-001", request_type="chapter_topic", documents=()):
        return create_video_request_checkout(
            student=student or self.student,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Differential calculus",
            request_type=request_type,
            instructions="Explain every step and show an exam method.",
            explanation_style="Worked examples",
            preferred_duration_minutes=60,
            idempotency_key=key,
            documents=documents,
        )

    def callback(self, request, **overrides):
        payload = {
            "m_payment_id": request.reference,
            "pf_payment_id": f"PF-{request.pk.hex[:12]}",
            "payment_status": "COMPLETE",
            "amount_gross": f"{request.amount:.2f}",
            "custom_str1": str(request.student.supabase_user_id),
            "custom_str2": request.reference,
            "signature": "synthetic-signature-never-sent",
        }
        payload.update({key: str(value) for key, value in overrides.items()})
        return payload

    def authenticated_client(self, student=None):
        student = student or self.student
        client = APIClient()
        client.force_authenticate(
            user=SupabaseStudentPrincipal(
                student=student,
                supabase_user_id=str(student.supabase_user_id),
                email=student.email,
            )
        )
        return client

    def pay(self, request):
        result = process_video_request_notification(self.callback(request), gateway=MockPayFastGateway())
        request.refresh_from_db()
        return result

    def test_new_aws_request_uploads_use_separate_private_store_and_expire_in_same_store(self):
        from django.conf import settings
        from django.core.files.storage import storages

        document = SimpleUploadedFile("worksheet.pdf", b"%PDF-1.4 synthetic", content_type="application/pdf")
        with (
            TemporaryDirectory() as aws,
            override_settings(
                AMARIS_VIDEO_REQUEST_DOCUMENTS_AWS=True,
                STORAGES={
                    **settings.STORAGES,
                    "video_request_documents_aws": {
                        "BACKEND": "django.core.files.storage.FileSystemStorage",
                        "OPTIONS": {"location": aws},
                    },
                },
            ),
        ):
            item = VideoRequest.objects.get(reference=self.create_checkout(documents=(document,)).request_reference)
            row = item.documents.get()
            self.assertTrue(row.storage_path.startswith("students/video-request/v1/"))
            self.assertTrue(storages["video_request_documents_aws"].exists(row.storage_path))
            self.assertFalse(storages["student_private"].exists(row.storage_path))
            item.payment_expires_at = timezone.now() - timedelta(seconds=5)
            item.save(update_fields=("payment_expires_at",))
            self.assertEqual(expire_unpaid_video_requests(), 1)
            self.assertFalse(storages["video_request_documents_aws"].exists(row.storage_path))

    def test_admin_tracker_follows_payment_to_access_by_the_requester(self):
        operator = get_user_model().objects.create_superuser(username="tracker-operator")
        tutor = get_user_model().objects.create_user(username="fixture-tutor", first_name="Demo", last_name="Tutor")
        item = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        self.client.force_login(operator)
        tracker = reverse("admin:amaris_video_workflow")
        student = self.authenticated_client()
        download_url = reverse("video-request-video", args=[item.reference])

        def report(*labels):
            response = self.client.get(tracker, {"ref": item.reference}, secure=True)
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response["Cache-Control"])
            for label in labels:
                self.assertContains(response, label)
            self.assertNotContains(response, "private/internal-tracker-fixture.mp4")
            self.assertNotContains(response, self.student.email)
            return response

        report("Not verified", "Not assigned", "No supported video reference", "Not enabled")
        self.assertEqual(student.get(download_url, secure=True).status_code, 404)
        self.pay(item)
        report(item.ticket_number, "Verified", "Paid and queued", "Not enabled")

        item.assigned_tutor = tutor
        item.status = VideoRequest.Status.TUTOR_ASSIGNED
        item.save()
        report("Demo Tutor", "Tutor assigned", "Not enabled")

        item.status = VideoRequest.Status.REVIEW
        item.video_provider = VideoRequest.VideoProvider.DIRECT
        item.video_external_id = "private/internal-tracker-fixture.mp4"
        item.save()
        asset = Path(self.storage_directory.name, item.video_external_id)
        asset.parent.mkdir()
        asset.write_bytes(b"synthetic original video")
        report("Private upload reference recorded", "Not marked ready", "Not enabled")
        self.assertEqual(student.get(download_url, secure=True).status_code, 404)

        item.status = VideoRequest.Status.READY
        # Exercise the same server-side save hook as the existing Admin editor.
        admin.site._registry[VideoRequest].save_model(None, item, None, True)
        report("Marked ready", "Enabled for requester", "does not confirm")
        metadata = student.get(reverse("video-request-status", args=[item.reference]), secure=True)
        self.assertEqual(metadata.data["video"]["direct_download_url"], download_url)
        outcome = student.get(download_url, secure=True)
        self.assertEqual(outcome.status_code, 200)
        self.assertEqual(b"".join(outcome.streaming_content), b"synthetic original video")
        self.assertEqual(self.authenticated_client(self.other_student).get(download_url, secure=True).status_code, 404)

        item.status = VideoRequest.Status.CANCELLED
        item.save()
        report("Cancelled", "Verified", "Not enabled")
        self.assertEqual(student.get(download_url, secure=True).status_code, 404)

    def test_tracker_is_superuser_only_read_only_and_discovers_from_admin_home(self):
        operator = get_user_model().objects.create_superuser(username="tracker-operator")
        staff = get_user_model().objects.create_user(username="tracker-staff", is_staff=True)
        tracker = reverse("admin:amaris_video_workflow")
        self.assertEqual(self.client.get(tracker, secure=True).status_code, 302)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(tracker, secure=True).status_code, 403)
        self.assertNotContains(self.client.get(reverse("admin:index"), secure=True), tracker)
        self.client.force_login(operator)
        self.assertContains(self.client.get(reverse("admin:index"), secure=True), tracker)
        self.assertEqual(self.client.head(tracker, secure=True).status_code, 200)
        self.assertEqual(self.client.post(tracker, {"status": "ready"}, secure=True).status_code, 405)

    def test_tracker_filters_and_paginates_with_constant_query_count(self):
        self.client.force_login(get_user_model().objects.create_superuser(username="tracker-operator"))
        base = {
            "student": self.student,
            "programme": "caps",
            "subject": "mathematics",
            "level": "Grade 12",
            "topic": "Synthetic",
            "request_type": VideoRequest.RequestType.CHAPTER_TOPIC,
            "amount": Decimal("450.00"),
        }
        tutor = get_user_model().objects.create_user(username="shared-tutor")
        bulk = [
            VideoRequest(
                **base,
                reference=f"fixture-{i}",
                idempotency_key=f"fixture-{i}",
                status=VideoRequest.Status.QUEUED,
                assigned_tutor=tutor,
                ticket_number=f"TICKET-{i}",
            )
            for i in range(31)
        ]
        VideoRequest.objects.bulk_create(bulk)
        tracker = reverse("admin:amaris_video_workflow")

        with CaptureQueriesContext(connection) as queries:
            first = self.client.get(tracker, {"status": "queued"}, secure=True)
        self.assertEqual(sum('FROM "content_videorequest"' in q["sql"] for q in queries), 2)
        self.assertEqual(sum('FROM "auth_user"' in q["sql"] for q in queries), 1)  # session user only
        self.assertFalse(any('"content_studentrecord"."email"' in q["sql"] for q in queries))
        self.assertEqual(len(first.context["rows"]), 30)
        self.assertContains(first, "status=queued&amp;page=2")
        self.assertEqual(len(self.client.get(tracker, {"status": "queued", "page": 2}, secure=True).context["rows"]), 1)
        self.assertEqual(len(self.client.get(tracker, {"ref": "TICKET-4"}, secure=True).context["rows"]), 1)
        self.assertContains(self.client.get(tracker, {"status": "ready"}, secure=True), "No video requests match")

    def test_checkout_is_server_priced_and_stores_private_document_metadata(self):
        document = SimpleUploadedFile(
            "calculus-paper.pdf",
            b"%PDF-1.4\nsynthetic test document\n%%EOF",
            content_type="application/pdf",
        )
        checkout = self.create_checkout(documents=[document])
        request = VideoRequest.objects.get(reference=checkout.request_reference)

        self.assertEqual(request.amount, Decimal("450.00"))
        self.assertEqual(checkout.fields["amount"], "450.00")
        self.assertIn("sandbox.payfast.co.za", checkout.gateway_url)
        stored = request.documents.get()
        self.assertEqual(stored.original_name, "calculus-paper.pdf")
        self.assertTrue(stored.storage_path.startswith(f"{self.student.supabase_user_id}/video-requests/"))
        self.assertTrue(Path(self.storage_directory.name, stored.storage_path).exists())

    def test_exam_and_complete_content_prices_are_server_owned(self):
        exam = self.create_checkout(key="video-exam-001", request_type="previous_exam")
        content = self.create_checkout(key="video-content-001", request_type="complete_content")
        self.assertEqual(VideoRequest.objects.get(reference=exam.request_reference).amount, Decimal("1800.00"))
        self.assertEqual(VideoRequest.objects.get(reference=content.request_reference).amount, Decimal("1800.00"))

    def test_rejects_spoofed_or_oversized_documents(self):
        spoofed = SimpleUploadedFile("fake.pdf", b"not a pdf", content_type="application/pdf")
        with self.assertRaises(PaymentSecurityError):
            self.create_checkout(key="video-doc-bad-001", documents=[spoofed])
        oversized = SimpleUploadedFile(
            "large.pdf",
            b"%PDF-" + b"x" * (10 * 1024 * 1024),
            content_type="application/pdf",
        )
        with self.assertRaises(PaymentSecurityError):
            self.create_checkout(key="video-doc-big-001", documents=[oversized])

    def test_checkout_page_claims_a_direct_upload_and_posts_files_too_big_for_memory(self):
        from content.models import DirectUpload

        key = "academy-media/uploads/v1/video-request/synthetic.pdf"
        row = DirectUpload.objects.create(
            owner=f"student:{self.student.supabase_user_id}",
            purpose="video-request",
            original_name="whole-book.pdf",
            content_type="application/pdf",
            size_bytes=1024**3,
            key=key,
            upload_id="synthetic",
            sha256="a" * 64,
            status="ready",
        )
        form = {
            "programme": "caps",
            "subject": "mathematics",
            "level": "Grade 12",
            "topic": "Differential calculus",
            "request_type": "chapter_topic",
            "preferred_duration_minutes": "60",
            "idempotency_key": "video-direct-001",
            "documents_upload": str(row.pk),
        }
        route = reverse("video-request-checkout")
        with patch("content.services.direct_uploads.s3_client") as s3:
            response = self.authenticated_client().post(route, form, format="multipart", secure=True)
            self.assertEqual(response.status_code, 201, response.data)
            s3.return_value.delete_object_tagging.assert_called_once()
            stored = VideoRequest.objects.get(idempotency_key="video-direct-001").documents.get()
            self.assertEqual((stored.storage_path, stored.size_bytes, stored.sha256), (key, 1024**3, "a" * 64))
            again = self.authenticated_client().post(
                route, {**form, "idempotency_key": "video-direct-002"}, format="multipart", secure=True
            )
            self.assertEqual(again.status_code, 400)
            self.assertIn("Choose it again", str(again.data))
        # Django keeps posted files over 2.5 MB on disk, and those cannot be copied with the form.
        big = SimpleUploadedFile("big.pdf", b"%PDF-" + b"x" * (3 * 1024 * 1024), content_type="application/pdf")
        form = {**form, "idempotency_key": "video-direct-003", "documents": big}
        del form["documents_upload"]
        response = self.authenticated_client().post(route, form, format="multipart", secure=True)
        self.assertEqual(response.status_code, 201, response.data)

    def test_verified_payment_creates_fifo_ticket_and_invoice(self):
        checkout = self.create_checkout()
        request = VideoRequest.objects.get(reference=checkout.request_reference)
        result = self.pay(request)

        self.assertTrue(result.accepted)
        self.assertEqual(request.status, VideoRequest.Status.QUEUED)
        self.assertIsNotNone(request.gateway_verified_at)
        self.assertIsNotNone(request.queue_entered_at)
        self.assertRegex(request.ticket_number, r"^AMARIS-VID-\d{4}-[A-F0-9]{8}$")
        self.assertRegex(request.invoice_number, r"^INV-VID-\d{8}-[A-F0-9]{10}$")
        self.assertEqual(video_request_queue_position(request), 1)

    def test_callback_rejects_tampered_amount_and_student(self):
        request = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        amount_result = process_video_request_notification(
            self.callback(request, amount_gross="1.00"),
            gateway=MockPayFastGateway(),
        )
        student_result = process_video_request_notification(
            self.callback(request, custom_str1=str(self.other_student.supabase_user_id)),
            gateway=MockPayFastGateway(),
        )
        self.assertFalse(amount_result.accepted)
        self.assertEqual(amount_result.reason, "tampered_amount")
        self.assertFalse(student_result.accepted)
        self.assertEqual(student_result.reason, "wrong_student")

    def test_late_verified_payment_requires_manual_review(self):
        request = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        VideoRequest.objects.filter(pk=request.pk).update(payment_expires_at=timezone.now() - timedelta(seconds=1))
        request.refresh_from_db()
        result = self.pay(request)
        self.assertTrue(result.accepted)
        self.assertEqual(request.status, VideoRequest.Status.PAYMENT_REVIEW)
        self.assertIsNone(request.ticket_number)

    def test_student_status_endpoint_prevents_cross_student_access(self):
        request = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        self.pay(request)
        own = self.authenticated_client().get(reverse("video-request-status", args=[request.reference]), secure=True)
        other = self.authenticated_client(self.other_student).get(
            reverse("video-request-status", args=[request.reference]),
            secure=True,
        )
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.data["queue_position"], 1)
        self.assertNotIn("provider_reference", own.data)
        self.assertNotIn("student", own.data)
        self.assertEqual(other.status_code, 404)

    def test_ready_video_is_released_only_to_owner_without_raw_url(self):
        request = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        self.pay(request)
        request.status = VideoRequest.Status.READY
        request.video_external_id = "privateYoutubeId"
        request.video_ready_at = timezone.now()
        request.full_clean()
        request.save()

        response = self.authenticated_client().get(
            reverse("video-request-status", args=[request.reference]),
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["video"]["youtube_video_id"], "privateYoutubeId")
        self.assertNotIn("youtube.com", str(response.data))

    def test_admin_chooses_vimeo_or_s3_for_a_requested_video(self):
        item = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        self.pay(item)
        status_url = reverse("video-request-status", args=[item.reference])
        vimeo = VideoAsset.objects.create(title="On Vimeo", provider="vimeo", vimeo_video_id="1234")
        s3 = VideoAsset.objects.create(title="On S3", provider="s3", aws_media_key="academy-media/videos/a.mp4")
        for video, reference, link in (
            (vimeo, "1234", "https://player.vimeo.com/video/1234"),
            (s3, "academy-media/videos/a.mp4", "https://signed.example.test/a.mp4"),
        ):
            with (
                self.subTest(video.provider),
                override_settings(ACADEMY_MEDIA_BUCKET="media"),
                patch("content.services.course_media.storages") as storages,
            ):
                storages.__getitem__.return_value.url.return_value = "https://signed.example.test/a.mp4"
                item.refresh_from_db()
                item.uploaded_video = video
                item.status = VideoRequest.Status.READY
                item.full_clean()
                item.save()
                self.assertEqual((item.video_provider, item.video_external_id), (video.provider, reference))
                released = self.authenticated_client().get(status_url, secure=True).data["video"]
                self.assertEqual((released["provider"], released["playback_url"]), (video.provider, link))
                self.assertEqual(released["youtube_video_id"], "")

        VideoRequest.objects.filter(pk=item.pk).update(gateway_verified_at=None)
        self.assertIsNone(self.authenticated_client().get(status_url, secure=True).data["video"])

    def test_vimeo_or_s3_request_needs_a_video_uploaded_there(self):
        item = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        item.video_provider = VideoRequest.VideoProvider.VIMEO
        with self.assertRaisesMessage(ValidationError, "Choose the video uploaded to Vimeo or AWS S3."):
            item.full_clean()
        item.uploaded_video = VideoAsset.objects.create(title="YouTube", youtube_video_id="abc")
        with self.assertRaisesMessage(ValidationError, "Choose a video uploaded to Vimeo or AWS S3."):
            item.full_clean()

    def test_ready_status_requires_private_video_reference(self):
        request = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        request.status = VideoRequest.Status.READY
        with self.assertRaises(ValidationError):
            request.full_clean()

    def test_ready_flag_without_verified_payment_does_not_release_requested_video(self):
        item = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        item.status = VideoRequest.Status.READY
        item.video_provider = VideoRequest.VideoProvider.DIRECT
        item.video_external_id = "private/test.mp4"
        item.save()
        path = Path(self.storage_directory.name, item.video_external_id)
        path.parent.mkdir()
        path.write_bytes(b"test video")
        student = self.authenticated_client()
        status_url = reverse("video-request-status", args=[item.reference])
        download_url = reverse("video-request-video", args=[item.reference])

        self.assertIsNone(student.get(status_url, secure=True).data["video"])
        self.assertEqual(student.get(download_url, secure=True).status_code, 404)
        VideoRequest.objects.filter(pk=item.pk).update(gateway_verified_at=timezone.now())
        self.assertEqual(student.get(status_url, secure=True).data["video"]["direct_download_url"], download_url)
        download = student.get(download_url, secure=True)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(b"".join(download.streaming_content), b"test video")

    def test_unpaid_request_cannot_be_moved_into_fulfilment(self):
        request = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        request.status = VideoRequest.Status.QUEUED
        with self.assertRaises(ValidationError):
            request.full_clean()

    def test_notifications_attach_invoice_then_send_ready_message(self):
        request = VideoRequest.objects.get(reference=self.create_checkout().request_reference)
        self.pay(request)
        self.assertEqual(deliver_video_request_notifications.run(), 2)
        request.refresh_from_db()
        self.assertIsNotNone(request.confirmation_sent_at)
        self.assertIsNotNone(request.position_one_sent_at)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(len(mail.outbox[0].attachments), 1)

        request.status = VideoRequest.Status.READY
        request.video_external_id = "readyVideoId"
        request.video_ready_at = timezone.now()
        request.save()
        self.assertEqual(deliver_video_request_notifications.run(), 1)
        request.refresh_from_db()
        self.assertIsNotNone(request.ready_notification_sent_at)
        self.assertEqual(len(mail.outbox), 3)
        self.assertNotIn("readyVideoId", mail.outbox[-1].body)

    def test_expired_unpaid_request_removes_private_documents(self):
        document = SimpleUploadedFile(
            "assignment.pdf",
            b"%PDF-1.4\nsynthetic\n%%EOF",
            content_type="application/pdf",
        )
        request = VideoRequest.objects.get(
            reference=self.create_checkout(key="video-expire-001", documents=[document]).request_reference
        )
        stored_path = request.documents.get().storage_path
        VideoRequest.objects.filter(pk=request.pk).update(payment_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(expire_unpaid_video_requests.run(), 1)
        request.refresh_from_db()
        self.assertEqual(request.status, VideoRequest.Status.CANCELLED)
        self.assertFalse(VideoRequestDocument.objects.filter(request=request).exists())
        self.assertFalse(Path(self.storage_directory.name, stored_path).exists())

    def test_a_request_whose_files_cannot_be_removed_does_not_hold_up_the_others(self):
        document = SimpleUploadedFile("paper.pdf", b"%PDF-1.4\nsynthetic\n%%EOF", content_type="application/pdf")
        # One on each side of the stuck request, so the result does not depend on the order.
        before, stuck, after = (
            VideoRequest.objects.get(reference=self.create_checkout(key=key, documents=files).request_reference)
            for key, files in (
                ("video-expire-before-001", []),
                ("video-expire-stuck-001", [document]),
                ("video-expire-after-001", []),
            )
        )
        VideoRequest.objects.update(payment_expires_at=timezone.now() - timedelta(seconds=1))

        with patch("django.core.files.storage.FileSystemStorage.delete", side_effect=OSError("Storage unavailable")):
            with self.assertRaises(OSError):
                expire_unpaid_video_requests.run()

        for request in (before, stuck, after):
            request.refresh_from_db()
        self.assertEqual(stuck.status, VideoRequest.Status.PENDING_PAYMENT)
        self.assertTrue(stuck.documents.exists())
        self.assertEqual({before.status, after.status}, {VideoRequest.Status.CANCELLED})

    def test_cleanup_rechecks_payment_before_deleting_private_documents(self):
        document = SimpleUploadedFile("paper.pdf", b"%PDF-1.4\nsynthetic\n%%EOF", content_type="application/pdf")
        request = VideoRequest.objects.get(
            reference=self.create_checkout(key="video-expire-race-001", documents=[document]).request_reference
        )
        stored_path = request.documents.get().storage_path
        VideoRequest.objects.filter(pk=request.pk).update(payment_expires_at=timezone.now() - timedelta(seconds=1))
        stale_candidate = VideoRequest.objects.get(pk=request.pk)
        self.pay(request)
        self.assertEqual(request.status, VideoRequest.Status.PAYMENT_REVIEW)

        with patch("content.tasks.VideoRequest.objects.filter") as candidates:
            candidates.return_value.prefetch_related.return_value.__getitem__.return_value = [stale_candidate]
            self.assertEqual(expire_unpaid_video_requests.run(), 0)

        self.assertTrue(request.documents.exists())
        self.assertTrue(Path(self.storage_directory.name, stored_path).exists())

    def test_cleanup_retains_metadata_for_retry_after_storage_failure(self):
        document = SimpleUploadedFile("paper.pdf", b"%PDF-1.4\nsynthetic\n%%EOF", content_type="application/pdf")
        request = VideoRequest.objects.get(
            reference=self.create_checkout(key="video-expire-retry-001", documents=[document]).request_reference
        )
        stored_path = request.documents.get().storage_path
        VideoRequest.objects.filter(pk=request.pk).update(payment_expires_at=timezone.now() - timedelta(seconds=1))

        with patch("django.core.files.storage.FileSystemStorage.delete", side_effect=OSError("Storage unavailable")):
            with self.assertRaises(OSError):
                expire_unpaid_video_requests.run()

        request.refresh_from_db()
        self.assertEqual(request.status, VideoRequest.Status.PENDING_PAYMENT)
        self.assertTrue(request.documents.exists())
        self.assertTrue(Path(self.storage_directory.name, stored_path).exists())
        self.assertEqual(expire_unpaid_video_requests.run(), 1)
        self.assertFalse(request.documents.exists())
        self.assertFalse(Path(self.storage_directory.name, stored_path).exists())
