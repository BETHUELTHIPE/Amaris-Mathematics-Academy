import hashlib
import io
import json
import uuid
from datetime import timedelta
from unittest.mock import patch
from zipfile import ZipFile

from botocore.exceptions import ClientError
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile, TemporaryUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from content.authentication import SupabaseStudentAuthentication
from content.models import (
    Announcement,
    AnnouncementMedia,
    Course,
    CourseCategory,
    DirectUpload,
    LibraryResource,
    ResourceAsset,
    TutorApplicationDocument,
)
from content.services import direct_uploads
from content.testing import REGISTRATION

PDF = b"%PDF-1.7\nSynthetic\n%%EOF"


class FakeS3:
    """The few S3 calls direct uploads make, with S3's own multipart rules."""

    def __init__(self):
        self.objects, self.tags, self.uploads, self.gets = {}, {}, {}, 0

    def create_multipart_upload(self, *, Bucket, Key, Tagging, ServerSideEncryption, **_):
        assert ServerSideEncryption == "AES256"
        self.uploads[Key] = {}
        self.tags[Key] = Tagging
        return {"UploadId": "upload-" + Key[-12:]}

    def generate_presigned_url(self, name, Params, ExpiresIn):
        return f"https://bucket.example/{Params['Key']}?part={Params['PartNumber']}&size={Params['ContentLength']}"

    def list_parts(self, *, Bucket, Key, UploadId):
        if Key not in self.uploads:
            raise ClientError({"Error": {"Code": "NoSuchUpload"}}, "ListParts")
        return {"Parts": [{"PartNumber": n, "Size": len(b), "ETag": str(n)} for n, b in self.uploads[Key].items()]}

    def complete_multipart_upload(self, *, Bucket, Key, UploadId, MultipartUpload):
        parts = self.uploads.pop(Key)
        self.objects[Key] = b"".join(parts[part["PartNumber"]] for part in MultipartUpload["Parts"])

    def get_object(self, *, Bucket, Key, Range=None):
        from botocore.response import StreamingBody

        self.gets += 1
        data = self.objects[Key]
        if Range:
            first, last = Range.removeprefix("bytes=").split("-")
            data = data[int(first) : int(last) + 1]
        return {"Body": StreamingBody(io.BytesIO(data), len(data))}

    def delete_object_tagging(self, *, Bucket, Key):
        self.tags.pop(Key, None)


@override_settings(AMARIS_DIRECT_UPLOADS_ENABLED=True, ACADEMY_MEDIA_BUCKET="synthetic-bucket")
class DirectUploadTests(TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        client = patch("content.services.direct_uploads.s3_client", return_value=self.s3)
        client.start()
        self.addCleanup(client.stop)
        self.user_id = uuid.uuid4()
        payload = {
            "id": str(self.user_id),
            "email": "person@example.test",
            "email_confirmed_at": "2026-10-01",
            "user_metadata": REGISTRATION,
        }
        token = patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload)
        token.start()
        self.addCleanup(token.stop)

    def call(self, method, route, *args, data=None):
        extra = {"content_type": "application/json", "data": json.dumps(data or {})} if method == "post" else {}
        return getattr(self.client, method)(
            reverse(route, args=args), HTTP_AUTHORIZATION="Bearer synthetic", secure=True, **extra
        )

    def upload(self, purpose, content, filename="paper.pdf"):
        begun = self.call("post", "direct-upload", purpose, data={"filename": filename, "size": len(content)})
        self.assertEqual(begun.status_code, 201, begun.data)
        row = DirectUpload.objects.get(pk=begun.data["id"])
        size = begun.data["part_size"]
        for number in range(1, begun.data["parts"] + 1):
            self.s3.uploads[row.key][number] = content[(number - 1) * size : number * size]
        return row, self.call("post", "direct-upload-finish", purpose, row.pk)

    def ready(self, purpose, content=PDF, filename="paper.pdf", owner="admin:1"):
        row = direct_uploads.begin(owner=owner, purpose=purpose, filename=filename, size=len(content))
        self.s3.uploads[row.key][1] = content
        return direct_uploads.finish(row)

    def test_a_file_of_exactly_one_gigabyte_is_allowed_and_one_byte_more_is_not(self):
        begun = self.call("post", "direct-upload", "video-request", data={"filename": "a.pdf", "size": 1024**3})
        self.assertEqual((begun.status_code, begun.data["parts"]), (201, 128))
        last = self.call("get", "direct-upload-parts", "video-request", begun.data["id"], 113)
        self.assertEqual(list(last.data["urls"]), list(range(113, 129)))
        refused = self.call("post", "direct-upload", "video-request", data={"filename": "a.pdf", "size": 1024**3 + 1})
        self.assertEqual(refused.status_code, 400)
        self.assertIn("up to 1 GB", str(refused.data))

    def test_parts_are_joined_hashed_and_only_the_owner_can_reach_them(self):
        content = PDF + b"x" * (direct_uploads.PART_BYTES + 5)
        row, finished = self.upload("video-request", content)
        self.assertEqual(finished.status_code, 200, finished.data)
        row.refresh_from_db()
        self.assertEqual((row.status, row.sha256), ("ready", hashlib.sha256(content).hexdigest()))
        self.assertEqual(self.s3.tags[row.key], "amaris-upload=unclaimed")
        self.assertNotIn("paper", row.key)
        # A repeated finish is harmless, and another account or purpose finds nothing.
        self.assertEqual(self.call("post", "direct-upload-finish", "video-request", row.pk).status_code, 200)
        self.assertEqual(self.call("post", "direct-upload-finish", "homework", row.pk).status_code, 404)
        DirectUpload.objects.update(owner=f"student:{uuid.uuid4()}")
        self.assertEqual(self.call("post", "direct-upload-finish", "video-request", row.pk).status_code, 404)
        self.assertEqual(self.client.post(reverse("direct-upload", args=["library"]), secure=True).status_code, 401)
        self.assertEqual(self.call("post", "direct-upload", "admin-library").status_code, 404)

    def test_finish_recovers_when_the_first_answer_was_lost(self):
        row = direct_uploads.begin(owner="admin:1", purpose="homework", filename="a.txt", size=5)
        self.s3.uploads.pop(row.key)
        self.s3.objects[row.key] = b"maths"
        self.assertEqual(direct_uploads.finish(row).status, "ready")

    def test_missing_parts_and_disguised_files_are_refused(self):
        row = direct_uploads.begin(
            owner="admin:1", purpose="homework", filename="a.pdf", size=direct_uploads.PART_BYTES + 1
        )
        self.s3.uploads[row.key][1] = b"x" * direct_uploads.PART_BYTES
        with self.assertRaisesMessage(ValidationError, "did not arrive"):
            direct_uploads.finish(row)
        for purpose, name in (("video-request", "a.pdf"), ("tutor-application", "a.png"), ("homework", "a.docx")):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                self.ready(purpose, b"<html>not what it says</html>", name)
        self.assertFalse(DirectUpload.objects.filter(status="ready").exists())
        with self.assertRaisesMessage(ValidationError, "not accepted"):
            direct_uploads.begin(owner="admin:1", purpose="homework", filename="a.exe", size=5)

    def test_images_and_office_files_are_checked_in_place(self):
        image = io.BytesIO()
        Image.new("RGB", (40, 40)).save(image, "PNG")
        self.assertEqual(self.ready("tutor-application", image.getvalue(), "id.png").status, "ready")
        with self.assertRaisesMessage(ValidationError, "does not match"):
            self.ready("tutor-application", image.getvalue(), "id.jpg")
        office = io.BytesIO()
        with ZipFile(office, "w") as archive:
            archive.writestr("[Content_Types].xml", "")
            archive.writestr("word/document.xml", "")
        self.assertEqual(self.ready("library", office.getvalue(), "a.docx").status, "ready")

    @override_settings(AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_GB=1, AMARIS_DIRECT_UPLOAD_SITE_DAILY_GB=2)
    def test_daily_allowances_protect_the_storage_bill(self):
        def begin(owner, size=1024**3):
            return direct_uploads.begin(owner=owner, purpose="homework", filename="a.pdf", size=size)

        begin("student:one")
        with self.assertRaisesMessage(ValidationError, "You have reached"):
            begin("student:one", 1)
        begin("student:two")
        with self.assertRaisesMessage(ValidationError, "The website has reached"):
            begin("student:three", 1)
        DirectUpload.objects.update(created_at=timezone.now() - timedelta(days=2))
        begin("student:one")
        with (
            override_settings(AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_FILES=1),
            self.assertRaisesMessage(ValidationError, "You have reached"),
        ):
            begin("student:one", 1)

    @override_settings(AMARIS_DIRECT_UPLOADS_ENABLED=False)
    def test_switched_off_uploads_say_so(self):
        response = self.call("post", "direct-upload", "video-request", data={"filename": "a.pdf", "size": 5})
        self.assertEqual(response.status_code, 503)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_a_tutor_applies_with_six_direct_uploads_and_downloads_one(self):
        names = ("id", "cv", "matric", "academic", "tertiary", "other")
        rows = {name: self.upload("tutor-application", PDF, f"{name}.pdf")[0] for name in names}
        form = {
            "full_name": "Synthetic Applicant",
            "phone": "+27 71 234 5678",
            "location": "Pretoria, South Africa",
            "qualification": "BSc Mathematics",
            "institution": "Synthetic University",
            "subjects": "Mathematics",
            "programmes": ["caps"],
            "levels": "Grade 12",
            "experience_years": "3",
            "teaching_experience": "Three years of mathematics tutoring.",
            "availability": "Weekday evenings, Zoom available.",
            "motivation": "I enjoy helping learners understand mathematics.",
            "consent": "true",
            **{f"document_{name}_upload": str(row.pk) for name, row in rows.items()},
        }
        with patch("content.tasks.deliver_tutor_application_acknowledgements.delay"):
            response = self.client.post(
                reverse("tutor-applications"), form, HTTP_AUTHORIZATION="Bearer synthetic", secure=True
            )
        self.assertEqual(response.status_code, 201, response.data)
        document = TutorApplicationDocument.objects.get(category="cv")
        rows["cv"].refresh_from_db()
        self.assertEqual((document.storage_path, document.sha256), (rows["cv"].key, rows["cv"].sha256))
        self.assertEqual((document.original_name, document.size_bytes), ("cv.pdf", len(PDF)))
        # Claimed files lose the tag that would make S3 delete them, and cannot be used twice.
        self.assertEqual(self.s3.tags, {})
        with self.assertRaises(ValidationError):
            direct_uploads.ready_file(rows["cv"].pk, purpose="tutor-application", owner=rows["cv"].owner)
        with patch("content.tutor_application_views.download_url", return_value="https://bucket.example/cv") as url:
            download = self.call("get", "tutor-application-document", document.pk)
        self.assertEqual((download.status_code, download["Location"]), (302, "https://bucket.example/cv"))
        url.assert_called_once_with(rows["cv"].key, "cv.pdf")

    def test_admin_pages_upload_and_save_large_files(self):
        admin = get_user_model().objects.create_superuser("boss", "boss@example.test", "synthetic-pass")
        self.client.force_login(admin)
        address = reverse("admin-direct-upload")

        def step(**data):
            return self.client.post(address, json.dumps(data), content_type="application/json", secure=True)

        begun = step(purpose="admin-library", step="begin", filename="book.pdf", size=len(PDF)).json()
        row = DirectUpload.objects.get(pk=begun["id"])
        self.assertEqual(
            list(step(purpose="admin-library", step="parts", id=begun["id"], first=1).json()["urls"]), ["1"]
        )
        self.s3.uploads[row.key][1] = PDF
        self.assertEqual(step(purpose="admin-library", step="finish", id=begun["id"]).status_code, 200)
        page = self.client.get(reverse("admin:content_libraryresource_add"), secure=True)
        self.assertContains(page, "data-direct-upload")
        self.assertContains(page, "content/admin-direct-upload.")
        saved = self.client.post(
            reverse("admin:content_libraryresource_add"),
            {
                "title": "Big book",
                "resource_type": "textbook",
                "subject": "Mathematics",
                "curriculum": "caps",
                "level": "Grade 12",
                "file-upload": begun["id"],
                "sharing_permitted": "on",
                "is_published": "on",
            },
            secure=True,
        )
        self.assertEqual(saved.status_code, 302, getattr(saved, "context", None) and saved.context["errors"])
        book = LibraryResource.objects.get()
        self.assertEqual((book.file.name, book.original_name, book.size_bytes), (row.key, "book.pdf", len(PDF)))
        self.assertEqual(step(purpose="admin-library", step="begin", filename="x.exe", size=1).status_code, 400)
        self.assertEqual(step(purpose="nonsense", step="begin").status_code, 400)
        get_user_model().objects.create_user("clerk", password="synthetic-pass", is_staff=True)
        self.client.login(username="clerk", password="synthetic-pass")
        self.assertEqual(step(purpose="admin-library", step="begin", filename="b.pdf", size=1).status_code, 403)

    def test_announcement_and_course_files_keep_the_uploaded_object(self):
        announcement = Announcement.objects.create(title="Notice", message="Hello")
        row = self.ready("admin-announcement")
        media = AnnouncementMedia(
            announcement=announcement,
            kind="pdf",
            title="Flyer",
            file=direct_uploads.ready_file(row.pk, purpose="admin-announcement"),
        )
        media.full_clean()
        media.save()
        self.assertEqual(AnnouncementMedia.objects.get().file.name, row.key)
        row = self.ready("admin-resource", b"anything", "macro.zip")
        category = CourseCategory.objects.create(name="Maths", slug="maths")
        course = Course.objects.create(title="Algebra", slug="algebra", price=100, category=category)
        ResourceAsset.objects.create(
            title="Pack",
            resource_type="notes",
            course=course,
            file=direct_uploads.ready_file(row.pk, purpose="admin-resource"),
        )
        self.assertEqual(ResourceAsset.objects.get().file.name, row.key)
        self.assertEqual(self.s3.tags, {})


class PostedFileTests(TestCase):
    def test_files_too_big_for_memory_survive_form_data(self):
        class Request:
            pass

        from django.http import QueryDict

        big = TemporaryUploadedFile("paper.pdf", "application/pdf", 5, None)
        request = Request()
        request.data = QueryDict(mutable=True)
        request.data.setlist("documents", [big, SimpleUploadedFile("b.pdf", PDF)])
        data = direct_uploads.form_data(request, ("documents",), purpose="video-request", owner="student:x")
        self.assertIs(data.getlist("documents")[0], big)
