from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms import ValidationError
from django.test import SimpleTestCase, override_settings

from content.admin import AnnouncementAttachmentForm
from content.services.announcement_storage import announcement_files, upload_ready


@override_settings(ANNOUNCEMENT_AWS_STORAGE_ENABLED=False)
class AnnouncementAwsVideoTests(SimpleTestCase):
    def file(self):
        return SimpleUploadedFile("pitch.MP4", b"\0\0\0\x18ftypisom", content_type="video/mp4")

    @patch("content.services.announcement_storage.legacy_ready", return_value=True)
    @patch("content.services.announcement_storage.default_storage.save")
    def test_video_never_falls_back_even_if_legacy_storage_is_working(self, legacy_save, legacy_ready):
        for filename in ("example.MP4", "example.webm"):
            with self.subTest(filename=filename):
                self.assertFalse(upload_ready(filename))
                with self.assertRaisesMessage(ImproperlyConfigured, "require private AWS S3"):
                    announcement_files.save(filename, self.file())
        legacy_save.assert_not_called()
        self.assertTrue(upload_ready("guide.pdf"))
        self.assertTrue(upload_ready("cover.png"))

    @patch("content.services.announcement_storage.legacy_ready", return_value=True)
    def test_admin_explains_that_no_video_was_saved(self, _legacy_ready):
        form = AnnouncementAttachmentForm()
        form.cleaned_data = {"file": self.file()}
        with self.assertRaisesMessage(ValidationError, "No video was saved"):
            form.clean_file()

    @override_settings(ANNOUNCEMENT_AWS_STORAGE_ENABLED=True, ACADEMY_MEDIA_BUCKET="private-example",
                       ACADEMY_MEDIA_REGION="eu-north-1",
                       STORAGES={key: {"BACKEND": "django.core.files.storage.InMemoryStorage"}
                                 for key in ("academy_media", "default", "staticfiles")})
    @patch("content.services.announcement_storage._client")
    @patch("content.services.announcement_storage.default_storage.save")
    def test_aws_is_the_only_video_target(self, legacy_save, aws_client):
        clip = self.file()
        self.assertTrue(upload_ready(clip.name))
        key = announcement_files.save(clip.name, clip)
        self.assertRegex(key, r"^marketing/announcements/aws-v1/[a-f0-9]{32}\.mp4$")
        options = aws_client.return_value.put_object.call_args.kwargs
        self.assertEqual(options["Bucket"], "private-example")
        self.assertEqual(options["Key"], key)
        self.assertEqual(options["ContentType"], "video/mp4")
        self.assertEqual(options["ServerSideEncryption"], "AES256")
        self.assertEqual(options["CacheControl"], "private, no-store")
        legacy_save.assert_not_called()
