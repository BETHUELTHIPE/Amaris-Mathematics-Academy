"""Role, archive identity and storage-integrity tests using synthetic users."""

import base64
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from . import tutor_textbook_archive as archive
from .authentication import SupabaseStudentAuthentication
from .models import TutorTeachingScope
from .testing import REGISTRATION


@override_settings(ACADEMY_MEDIA_BUCKET=archive.BUCKET, ACADEMY_MEDIA_REGION=archive.REGION)
class TutorTextbookArchiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        tutor = get_user_model().objects.create_user(username="fixture-tutor", email="tutor@example.test")
        tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
        for grade in range(7, 13):
            TutorTeachingScope.objects.create(tutor=tutor, curriculum="caps", level=f"Grade {grade}")

    def setUp(self):
        self.client = APIClient()
        self.token_id = str(uuid4())

    def verified(self, route, email="tutor@example.test", method="get"):
        payload = {
            "id": self.token_id,
            "email": email,
            "email_confirmed_at": "2026-12-14T00:00:00Z",
            "user_metadata": REGISTRATION,
        }
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return getattr(self.client, method)(route, secure=True, HTTP_AUTHORIZATION="Bearer fixture-archive-token")

    def test_tutor_list_includes_exact_learner_collection_without_keys(self):
        response = self.verified(reverse("tutor-library"))
        self.assertEqual(response.status_code, 200)
        books = response.data["archive_textbooks"]
        self.assertEqual(len(books), 28)
        self.assertEqual(sum(book["format"] == "pdf" for book in books), 20)
        self.assertEqual({book["grade"] for book in books}, set(range(7, 13)))
        self.assertEqual(sum(book["bytes"] for book in books), 1020649400)
        self.assertNotIn("s3", str(books))
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_archive_is_filtered_and_unassigned_book_never_signed(self):
        TutorTeachingScope.objects.exclude(level__in=("Grade 9", "Grade 11")).update(active=False)
        tutor = get_user_model().objects.get(username="fixture-tutor")
        TutorTeachingScope.objects.create(tutor=tutor, curriculum="ieb", level="Grade 10")
        listed = self.verified(reverse("tutor-library"))
        self.assertEqual({book["grade"] for book in listed.data["archive_textbooks"]}, {9, 11})
        allowed = next(uid for uid, book in archive.books().items() if book["grade"] == 9)
        blocked = next(uid for uid, book in archive.books().items() if book["grade"] == 10)
        with patch.object(archive, "signed_book_url", return_value="https://staging.example.test/short-lived") as sign:
            self.assertEqual(self.verified(reverse("tutor-library-download", args=[blocked])).status_code, 404)
            sign.assert_not_called()
            self.assertEqual(self.verified(reverse("tutor-library-download", args=[allowed])).status_code, 302)
            sign.assert_called_once()

    def test_unauthorized_and_student_routes_cannot_issue_archive_links(self):
        obj_id = next(iter(archive.books()))
        target = reverse("tutor-library-download", args=[obj_id])
        with patch.object(archive, "signed_book_url") as sign:
            self.assertEqual(self.client.get(target, secure=True).status_code, 401)
            self.assertEqual(self.verified(target, "student@example.test").status_code, 401)
            response = self.verified(reverse("student-library"), "student@example.test")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("archive_textbooks", response.data)
            student_download = reverse("student-library-download", args=[obj_id])
            self.assertEqual(self.verified(student_download, "student@example.test").status_code, 404)
            update = reverse("tutor-library-update", args=[obj_id])
            self.assertEqual(self.verified(update, method="patch").status_code, 404)
            sign.assert_not_called()

    def test_pdf_preview_download_expiry_and_file_integrity(self):
        obj_id, book = next((uid, item) for uid, item in archive.books().items() if item["format"] == "pdf")
        checksum = base64.b64encode(bytes.fromhex(book["sha256"])).decode("ascii")
        expected = {"ChecksumSHA256": checksum, "ContentLength": book["bytes"], "ContentType": "application/pdf"}
        route = reverse("tutor-library-download", args=[obj_id])
        with patch.object(archive, "s3") as get_client:
            client = get_client.return_value
            client.generate_presigned_url.return_value = "https://staging.example.test/short-lived"
            client.head_object.return_value = expected
            for extra, disposition in (("?view=inline", "inline"), ("", "attachment")):
                response = self.verified(route + extra)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Cache-Control"], "private, no-store")
                args = client.generate_presigned_url.call_args.kwargs
                self.assertEqual(args["ExpiresIn"], 300)
                self.assertIn(disposition, args["Params"]["ResponseContentDisposition"])
                self.assertEqual(args["Params"]["Key"], archive.archive_key(book))
            client.head_object.return_value = {**expected, "ChecksumSHA256": "changed"}
            self.assertEqual(self.verified(route).status_code, 503)
            self.assertEqual(client.generate_presigned_url.call_count, 2)

    def test_epub_download_only_and_missing_manifest_id_denied(self):
        obj_id = next(uid for uid, book in archive.books().items() if book["format"] == "epub")
        with patch.object(archive, "signed_book_url", return_value="https://staging.example.test/short-lived") as sign:
            target = reverse("tutor-library-download", args=[obj_id])
            self.assertEqual(self.verified(target + "?view=inline").status_code, 400)
            self.assertEqual(self.verified(target).status_code, 302)
            self.assertEqual(self.verified(reverse("tutor-library-download", args=[uuid4()])).status_code, 404)
            self.assertEqual(sign.call_count, 1)

    @override_settings(ACADEMY_MEDIA_BUCKET="another-bucket")
    def test_archive_is_disabled_outside_exact_staging_bucket(self):
        response = self.verified(reverse("tutor-library"))
        self.assertEqual(response.data["archive_textbooks"], [])
        obj_id = next(iter(archive.books()))
        self.assertEqual(self.verified(reverse("tutor-library-download", args=[obj_id])).status_code, 404)
