import io
import uuid
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from asgiref.sync import async_to_sync
from botocore.response import StreamingBody
from botocore.exceptions import ClientError
from django.core import signing
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from content.authentication import SupabaseStudentPrincipal
from content.math_tutor_assets import MathTutorAsset
from content.math_tutor_views import SALT
from content.math_tutor_quota import start_generation
from content.models import StudentRecord


@override_settings(AMARIS_MATH_TUTOR_ENABLED=True, AMARIS_MATH_TUTOR_API_KEY="fixture",
                   AMARIS_MATH_TUTOR_S3_BUCKET="private-test")
class VaultTests(APITestCase):
    def setUp(self):
        self.students = [
            StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email=f"student{i}@example.test",
                                         first_name="Private", last_name="Student", mobile="+12025550142")
            for i in range(2)
        ]
        for name, fake in (
            ("content.math_tutor_views.paid_access", True),
            ("content.math_tutor_vault.reserve_usage", None),
            ("content.math_tutor_vault.s3", Mock()),
        ):
            p = patch(name, return_value=fake)
            mocked = p.start()
            self.addCleanup(p.stop)
            if name.endswith(".s3"):
                self.s3 = mocked.return_value
        self.login(self.students[0])

    def login(self, student):
        self.client.force_authenticate(SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email))

    def test_source_upload_multipart_and_original_only_for_owner(self):
        data = b"%PDF-1.4 fixture"
        data_meta = {"kind":"source","grade":"grade-12","topic":"Slope Private Student","mime":"application/pdf","size":len(data)}
        self.s3.create_multipart_upload.return_value = {"UploadId": "fixture-upload"}
        r = self.client.post(reverse("student-math-vault"), data_meta, format="json", secure=True)
        self.assertEqual(r.status_code, 201)
        asset = MathTutorAsset.objects.get(id=r.data["id"])
        self.assertIn("/grade-12/", asset.key)
        self.assertFalse(asset.key.startswith("students/math-tutor/v1/lessons/"))
        for value in ["example.test", "Private", "Slope", "+1202"]:
            self.assertNotIn(value, asset.key)
        arg = [asset.pk]
        part = reverse("student-math-vault-part", args=arg+[1])
        finish = reverse("student-math-vault-finish", args=arg)
        self.assertEqual(self.client.get(reverse("student-math-vault-watch", args=arg), secure=True).status_code, 404)
        self.login(self.students[1])
        self.assertEqual(self.client.put(part, data, content_type="application/octet-stream", secure=True).status_code, 404)
        self.assertEqual(self.client.post(finish, {}, format="json", secure=True).status_code, 404)
        self.s3.upload_part.assert_not_called()
        self.login(self.students[0])
        self.s3.list_parts.return_value = {"Parts": []}
        self.assertEqual(self.client.post(finish, {}, format="json", secure=True).status_code, 400)
        self.assertEqual(self.client.put(part, b"x"*len(data), content_type="application/octet-stream", secure=True).status_code, 400)
        self.assertEqual(self.client.put(part, data, content_type="application/octet-stream", secure=True).status_code, 204)
        self.s3.list_parts.return_value = {"Parts": [{"PartNumber": 1, "Size": len(data), "ETag": "\"fixture\""}]}
        self.s3.head_object.return_value = {"ContentLength": len(data), "ContentType": "application/pdf"}
        self.assertEqual(self.client.post(finish, {}, format="json", secure=True).status_code, 200)
        self.assertEqual(self.client.post(finish, {}, format="json", secure=True).status_code, 200)
        self.s3.complete_multipart_upload.assert_called_once()

    def test_lesson_uses_grade_topic_and_source_from_own_signed_solution(self):
        source = MathTutorAsset.objects.create(student=self.students[0], kind="source", status="ready",
                                              grade="grade-11", topic="Functions", mime="application/pdf",
                                              byte_count=8, key="private-source")
        token = signing.dumps({"student":self.students[0].pk,"grade":"grade-11","topic":"Functions",
                               "source":str(source.pk), "narration":["fixture"]}, salt=SALT)
        generation, _, _ = start_generation(self.students[0], uuid.uuid4(), token)
        payload = {"kind":"lesson","grade":"other","topic":"wrong","mime":"video/webm","size":8,
                   "solution_token":token, "generation_id":str(generation.pk)}
        self.s3.create_multipart_upload.return_value = {"UploadId": "lesson-upload"}
        self.login(self.students[1])
        self.assertEqual(self.client.post(reverse("student-math-vault"), payload, format="json", secure=True).status_code, 403)
        self.s3.create_multipart_upload.assert_not_called()
        self.login(self.students[0])
        r = self.client.post(reverse("student-math-vault"), payload, format="json", secure=True)
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.data["grade"],r.data["topic"],r.data["source_id"]), ("grade-11","Functions",str(source.pk)))
        self.assertTrue(MathTutorAsset.objects.get(pk=r.data["id"]).key.startswith("students/math-tutor/v1/lessons/"))
        retry = self.client.post(reverse("student-math-vault"), payload, format="json", secure=True)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data["id"], r.data["id"])
        self.s3.create_multipart_upload.assert_called_once()

    def test_watch_has_no_share_url_only_owner_and_streams_exact_range(self):
        record = MathTutorAsset.objects.create(student=self.students[0], kind="lesson", status="ready",
                                              grade="grade-11", topic="Functions", mime="video/webm",
                                              byte_count=9, key="private-lesson")
        path = reverse("student-math-vault-watch",args=[record.pk])
        self.login(self.students[1])
        self.assertEqual(self.client.get(path, secure=True).status_code, 404)
        self.assertEqual(self.client.get(reverse("student-math-vault"), secure=True).data["items"], [])
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.get(path, secure=True).status_code, (401, 403))
        self.s3.get_object.assert_not_called()
        self.login(self.students[0])
        self.assertEqual(self.client.get(path, HTTP_RANGE="bytes=0-1,4-5", secure=True).status_code, 416)
        self.s3.get_object.return_value = {"Body": StreamingBody(io.BytesIO(b"234"), 3)}
        response = self.client.get(path, HTTP_RANGE="bytes=2-4", secure=True)
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["Content-Range"], "bytes 2-4/9")
        self.assertEqual(response.headers["Content-Disposition"], "inline")
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertNotIn("Location", response.headers)
        async def collect():
            return b"".join([chunk async for chunk in response.streaming_content])
        self.assertEqual(async_to_sync(collect)(), b"234")
        self.s3.get_object.assert_called_once_with(Bucket="private-test", Key=record.key, Range="bytes=2-4")

    def lesson(self, student=None, topic="Number patterns", **options):
        values = dict(kind="lesson", status="ready", grade="grade-11", mime="video/mp4",
                      byte_count=16, key=f"test/{uuid.uuid4()}")
        return MathTutorAsset.objects.create(student=student or self.students[0], topic=topic, **(values | options))

    def test_search_all_pages_is_private_and_filters_sast_midnight(self):
        old = self.lesson(topic="Number patterns")
        MathTutorAsset.objects.filter(pk=old.pk).update(created_at=datetime(2026, 1, 2, 22, 0, tzinfo=timezone.utc))
        self.lesson(student=self.students[1], topic="Number patterns")
        self.lesson(topic="Number patterns", status="deleted")
        self.lesson(topic="Number patterns", kind="source", mime="application/pdf")
        for _ in range(42):
            self.lesson(topic="Algebra")
        url = reverse("student-math-vault")
        first = self.client.get(url, {"kind": "lesson"}, secure=True).data
        self.assertEqual(first["next_offset"], 40)
        self.assertNotIn(str(old.pk), {item["id"] for item in first["items"]})
        match = self.client.get(url, {"kind": "lesson", "q": "patterns NUMBER", "date": "2026-01-03"}, secure=True)
        self.assertEqual([item["id"] for item in match.data["items"]], [str(old.pk)])
        self.assertEqual(self.client.get(url, {"q": "patterns", "date": "2026-01-02"}, secure=True).data["items"], [])
        self.assertEqual(self.client.get(url, {"date": "2026-02-30"}, secure=True).status_code, 400)

    def test_delete_only_owner_and_never_reuses_quota_or_upload(self):
        source = self.lesson(kind="source", mime="application/pdf")
        token = signing.dumps({"student": self.students[0].pk, "grade": "grade-11", "topic": source.topic,
                               "source": str(source.pk), "narration": ["test"]}, salt=SALT)
        generation, _, _ = start_generation(self.students[0], uuid.uuid4(), token)
        video = self.lesson(source=source, generation=generation)
        url = reverse("student-math-vault-delete", args=[video.pk])
        self.login(self.students[1])
        self.assertEqual(self.client.delete(url, secure=True).status_code, 404)
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.delete(url, secure=True).status_code, (401, 403))
        self.login(self.students[0])
        self.assertEqual(self.client.delete(reverse("student-math-vault-delete", args=[source.pk]), secure=True).status_code, 404)
        self.s3.delete_object.assert_not_called()
        self.s3.delete_object.side_effect = ClientError({"Error": {"Code": "AccessDenied"}}, "DeleteObject")
        self.assertEqual(self.client.delete(url, secure=True).status_code, 503)
        video.refresh_from_db()
        self.assertEqual(video.status, "ready")
        self.s3.delete_object.reset_mock(side_effect=True)
        self.assertEqual(self.client.delete(url, secure=True).status_code, 204)
        self.assertEqual(self.client.delete(url, secure=True).status_code, 204)
        self.s3.delete_object.assert_called_once_with(Bucket="private-test", Key=video.key)
        video.refresh_from_db()
        source.refresh_from_db()
        self.assertEqual(video.status, "deleted")
        self.assertEqual(source.status, "ready")
        self.assertTrue(generation.__class__.objects.filter(pk=generation.pk).exists())
        self.assertEqual(self.client.get(reverse("student-math-vault-watch", args=[video.pk]), secure=True).status_code, 404)
        self.assertEqual(self.client.post(reverse("student-math-vault-finish", args=[video.pk]), secure=True).status_code, 404)
        request = {"kind": "lesson", "grade": "grade-11", "topic": source.topic, "mime": "video/mp4", "size": 16,
                   "solution_token": token, "generation_id": str(generation.pk)}
        self.assertEqual(self.client.post(reverse("student-math-vault"), request, format="json", secure=True).status_code, 400)
        self.s3.create_multipart_upload.assert_not_called()
