import uuid
from io import BytesIO
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .authentication import SupabaseStudentPrincipal
from .models import StudentRecord, VideoAsset, VideoRequest


class StorageStub:
    clip = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00" + b"review-fixture-bytes"

    def __init__(self):
        self.reserved = {}
        self.objects = {}

    def generate_presigned_url(self, operation, Params, ExpiresIn):  # noqa: N803
        assert operation == "put_object"
        assert ExpiresIn == 1800 and Params["IfNoneMatch"] == "*"
        self.reserved[Params["Key"]] = Params
        return "https://storage.example.test/upload"

    def head_object(self, *, Bucket, Key):  # noqa: N803
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {
            "ContentType": "video/mp4",
            "ContentLength": len(self.objects[Key]),
            "ServerSideEncryption": "AES256",
        }

    def get_object(self, *, Bucket, Key, Range=None):  # noqa: N803
        attrs = self.head_object(Bucket=Bucket, Key=Key)
        data = self.objects[Key]
        if Range:
            end = int(Range.partition("-")[2])
            attrs["ContentRange"] = f"bytes 0-{end}/{len(data)}"
            data = data[:end + 1]
        return {**attrs, "ContentLength": len(data), "Body": BytesIO(data)}


@override_settings(ACADEMY_MEDIA_BUCKET="synthetic-test-bucket")
class RequestedVideoUploadTests(TestCase):
    def setUp(self):
        cache.clear()
        self.enterContext(override_settings(STORAGES={
            **settings.STORAGES,
            "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
        }))
        user_model = get_user_model()
        self.tutor = user_model.objects.create_user(username="assigned", email="assigned@example.test")
        self.other_tutor = user_model.objects.create_user(username="other", email="other@example.test")
        self.staff = user_model.objects.create_superuser(username="reviewer", email="staff@example.test")
        group, _ = Group.objects.get_or_create(name="Tutors")
        for tutor in (self.tutor, self.other_tutor):
            tutor.groups.add(group)
        self.student = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email="buyer@example.test")
        self.other_student = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email="notbuyer@example.test")
        self.item = self.make_request("paid")
        self.unpaid = self.make_request("unpaid", paid=False)
        self.s3 = StorageStub()
        self.enterContext(patch("content.services.course_media.s3_client", return_value=self.s3))
        self.enterContext(patch("content.services.requested_video_media.s3_client", return_value=self.s3))
        self.validate = self.enterContext(patch("content.tutor_views.SupabaseStudentAuthentication._validate_token"))

    def make_request(self, label, *, paid=True):
        now = timezone.now() if paid else None
        return VideoRequest.objects.create(
            reference=f"request-{label}", idempotency_key=f"test-request-{label}", student=self.student,
            assigned_tutor=self.tutor, programme="caps", subject="mathematics", level="Grade 12",
            topic="Algebra", request_type="chapter_topic", amount=450,
            status=VideoRequest.Status.TUTOR_ASSIGNED, gateway_verified_at=now, paid_at=now,
            queue_entered_at=now, ticket_number=f"TEST-{label}" if paid else None,
        )

    def tutor_headers(self, user):
        self.validate.return_value = {
            "id": "synthetic-tutor", "email": user.email, "email_confirmed_at": "2026-10-10",
        }
        return {"HTTP_AUTHORIZATION": "Bearer synthetic-test", "secure": True}

    def access(self, user):
        client = APIClient()
        if user:
            client.force_authenticate(user=SupabaseStudentPrincipal(
                student=user, supabase_user_id=str(user.supabase_user_id), email=user.email,
            ))
        return client

    def post(self, action, payload, tutor):
        return self.client.post(
            reverse(f"tutor-requested-video-{action}"), payload,
            content_type="application/json", **self.tutor_headers(tutor),
        )

    def begin(self, item, tutor, filename="lesson.mp4"):
        return self.post(
            "start", {"request_id": str(item.pk), "filename": filename, "size": len(self.s3.clip)}, tutor,
        )

    def test_assigned_paid_tutor_submits_and_only_staff_can_release_private_bytes(self):
        listing = self.client.get(
            reverse("tutor-requested-video-list"), **self.tutor_headers(self.tutor),
        ).json()["requests"]
        self.assertEqual([row["id"] for row in listing], [str(self.item.pk)])
        self.assertNotIn("video_external_id", listing[0])
        self.assertEqual(self.begin(self.item, self.other_tutor).status_code, 404)
        self.assertEqual(self.begin(self.unpaid, self.tutor).status_code, 404)
        self.assertEqual(self.begin(self.item, self.tutor, filename="lesson.webm").status_code, 400)

        issued = self.begin(self.item, self.tutor)
        self.assertEqual(issued.status_code, 201)
        key = next(iter(self.s3.reserved))
        self.assertIn("/requests/" + self.item.pk.hex + "/", key)
        draft = {"request_id": str(self.item.pk), "ticket": issued.json()["ticket"], "status": "ready"}
        self.assertEqual(self.post("finish", draft, self.other_tutor).status_code, 404)
        self.assertEqual(self.post("finish", draft, self.tutor).status_code, 400)
        self.s3.objects[key] = self.s3.clip
        wrong_request = self.make_request("different")
        self.assertEqual(
            self.post("finish", {**draft, "request_id": str(wrong_request.pk)}, self.tutor).status_code, 400,
        )
        self.assertEqual(self.post("finish", draft, self.tutor).status_code, 200)
        self.assertEqual(self.post("finish", draft, self.tutor).status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, VideoRequest.Status.REVIEW)
        self.assertEqual(self.item.video_external_id, key)
        self.assertFalse(VideoAsset.objects.exists())

        playback = reverse("video-request-video", args=(self.item.reference,))
        review = reverse("admin:content_videorequest_review_video", args=(self.item.pk,))
        change = reverse("admin:content_videorequest_change", args=(self.item.pk,))
        self.assertEqual(self.access(self.student).get(playback, secure=True).status_code, 404)
        self.assertEqual(self.access(None).get(review, secure=True).status_code, 302)

        staff = Client()
        staff.force_login(self.staff)
        response = staff.get(review, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), self.s3.clip)
        form = {
            "assigned_tutor": self.tutor.pk, "status": "ready",
            "documents-TOTAL_FORMS": "0", "documents-INITIAL_FORMS": "0",
            "documents-MIN_NUM_FORMS": "0", "documents-MAX_NUM_FORMS": "1000", "_save": "Save",
        }
        self.s3.objects.clear()
        response = staff.post(change, form, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Private S3 could not verify")
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, VideoRequest.Status.REVIEW)
        self.s3.objects[key] = self.s3.clip
        response = staff.post(change, form, secure=True)
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, VideoRequest.Status.READY)
        self.assertIsNotNone(self.item.video_ready_at)

        own = self.access(self.student)
        state = own.get(reverse("video-request-status", args=(self.item.reference,)), secure=True).json()
        self.assertEqual(state["video"]["provider"], "direct")
        self.assertNotIn(key, str(state))
        response = own.get(playback, secure=True, headers={"Range": "bytes=0-7"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Content-Range"], f"bytes 0-7/{len(self.s3.clip)}")
        self.assertEqual(b"".join(response.streaming_content), self.s3.clip[:8])
        self.assertEqual(own.get(playback, secure=True, headers={"Range": "bytes=0-1,3-4"}).status_code, 416)
        self.assertEqual(self.access(self.other_student).get(playback, secure=True).status_code, 404)
        self.assertIn(self.access(None).get(playback, secure=True).status_code, (401, 403))
        self.item.gateway_verified_at = None
        self.item.save(update_fields=("gateway_verified_at",))
        self.assertEqual(own.get(playback, secure=True).status_code, 404)

    def test_tutor_reassignment_between_ticket_and_finalize_blocks_old_owner(self):
        issued = self.begin(self.item, self.tutor)
        self.assertEqual(issued.status_code, 201)
        self.item.assigned_tutor = self.other_tutor
        self.item.save(update_fields=("assigned_tutor",))
        key = next(iter(self.s3.reserved))
        self.s3.objects[key] = self.s3.clip
        draft = {"request_id": str(self.item.pk), "ticket": issued.json()["ticket"]}
        self.assertEqual(self.post("finish", draft, self.tutor).status_code, 404)
        self.assertEqual(self.post("finish", draft, self.other_tutor).status_code, 400)
