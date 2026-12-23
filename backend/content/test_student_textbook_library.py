import base64
import os
from types import SimpleNamespace
from unittest.mock import patch

from django.urls import reverse
from rest_framework.test import APIClient, APISimpleTestCase

from .student_textbook_views import BOOKS, MIME


class StudentTextbookTests(APISimpleTestCase):
    def setUp(self):
        self.authenticate("caps", "Grade 10")
        self.pdf = next(
            row for row in BOOKS if row["curriculum"] == "caps" and row["level"] == 10 and row["format"] == "pdf"
        )
        self.epub = next(
            row for row in BOOKS if row["curriculum"] == "caps" and row["level"] == 10 and row["format"] == "epub"
        )

    def authenticate(self, curriculum, level):
        student = SimpleNamespace(curriculum=curriculum, academic_level=level)
        self.client.force_authenticate(user=SimpleNamespace(pk=1, is_authenticated=True, student=student))

    def path(self, row):
        return reverse("student-textbook-file", kwargs={"book_id": row["id"]})

    def test_catalogue_has_exact_grade_and_curriculum_no_storage_keys(self):
        result = self.client.get(reverse("student-textbooks"), secure=True)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.data["books"])
        self.assertEqual({(row["curriculum"], row["level"]) for row in result.data["books"]}, {("caps", 10)})
        self.assertNotIn("key", result.data["books"][0])
        self.assertNotIn("sha256", result.data["books"][0])
        self.assertEqual(result["Cache-Control"], "private, no-store")

    @patch("content.student_textbook_views.s3")
    def test_anonymous_and_unknown_book_cannot_access_storage(self, storage):
        result = APIClient().get(self.path(self.pdf), secure=True)
        self.assertIn(result.status_code, (401, 403))
        self.authenticate("caps", "Grade 10")
        result = self.client.get(reverse("student-textbook-file", kwargs={"book_id": "unknown"}), secure=True)
        self.assertEqual(result.status_code, 404)
        storage.assert_not_called()

    @patch("content.student_textbook_views.s3")
    def test_unmatched_grade_curriculum_and_unreviewed_alias_never_sign(self, storage):
        path = self.path(self.pdf)
        for curriculum, level in (("caps", "Grade 12"), ("ieb", "Grade 10"), ("", ""), ("ncv", "NCV Level 3")):
            self.authenticate(curriculum, level)
            self.assertEqual(self.client.get(path, secure=True).status_code, 404)
        self.assertEqual(self.client.get(reverse("student-textbooks"), secure=True).data["books"], [])
        self.authenticate("ieb", "Grade 10")
        rows = self.client.get(reverse("student-textbooks"), secure=True).data["books"]
        self.assertTrue(rows)
        self.assertTrue(all(row["supplementary"] and row["level"] == 10 and row["curriculum"] == "ieb" for row in rows))
        storage.assert_not_called()

    @patch("content.student_textbook_views.s3")
    def test_verified_pdf_download_and_read_and_epub_download(self, storage):
        client = storage.return_value
        client.generate_presigned_url.return_value = (
            "https://fixture.s3.eu-north-1.amazonaws.com/book?signature=fixture"
        )
        with patch.dict(os.environ, {"AMARIS_MATH_CURRICULUM_BUCKET": "fixture"}):
            for row, mode in ((self.pdf, "read"), (self.pdf, "download"), (self.epub, "download")):
                client.head_object.return_value = {
                    "ContentLength": row["bytes"],
                    "ChecksumSHA256": base64.b64encode(bytes.fromhex(row["sha256"])).decode(),
                    "ServerSideEncryption": "AES256",
                    "ContentType": MIME[row["format"]],
                }
                response = self.client.get(self.path(row), {"mode": mode}, secure=True)
                self.assertEqual(response.status_code, 302)
                params = client.generate_presigned_url.call_args.kwargs["Params"]
                self.assertEqual(params["Key"], row["key"])
                self.assertTrue(
                    params["ResponseContentDisposition"].startswith("inline" if mode == "read" else "attachment")
                )
                self.assertEqual(client.generate_presigned_url.call_args.kwargs["ExpiresIn"], 900)
            self.assertEqual(self.client.get(self.path(self.epub), {"mode": "read"}, secure=True).status_code, 400)
            client.head_object.return_value["ChecksumSHA256"] = "bad"
            self.assertEqual(self.client.get(self.path(self.epub), secure=True).status_code, 503)
