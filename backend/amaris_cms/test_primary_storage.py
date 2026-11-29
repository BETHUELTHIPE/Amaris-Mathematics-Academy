from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from botocore.exceptions import ClientError
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.test import SimpleTestCase, override_settings
from storages.backends.s3 import S3Storage

from amaris_cms.storage import AWS_STORAGE_BUCKETS, AwsPrimaryStorage, aws_file_storages

PROJECT = "epkcuseloinygkakxxdu"
LEGACY_TUTOR_KEY = "tutor-applications/legacy/document.pdf"


def configuration(project=PROJECT, admin_location="cms", access_key="synthetic-key", secret_key="synthetic-secret"):
    return aws_file_storages(project, admin_location, access_key=access_key, secret_key=secret_key, security_token="")


class AwsPrimaryStorageTests(SimpleTestCase):
    def test_normal_django_storage_entry_points_use_the_expected_private_s3_prefixes(self):
        for project in AWS_STORAGE_BUCKETS:
            with override_settings(STORAGES=configuration(project, admin_location="")):
                for alias, folder in (
                    ("default", "django-admin"),
                    ("student_private", "students"),
                    ("tutor_qualifications", "tutors"),
                ):
                    with self.subTest(project=project, alias=alias):
                        storage = storages[alias]
                        assert isinstance(storage, AwsPrimaryStorage)
                        aws_bucket = AWS_STORAGE_BUCKETS[project]
                        url = urlsplit(storage.url("reports/doc.pdf", expire=120))
                        self.assertEqual(url.netloc, f"{aws_bucket}.s3.eu-north-1.amazonaws.com")
                        self.assertEqual(url.path, f"/{folder}/reports/doc.pdf")
                        self.assertEqual(parse_qs(url.query)["X-Amz-Expires"], ["120"])
                        self.assertIn("X-Amz-Signature", parse_qs(url.query))

    @override_settings(STORAGES=configuration())
    def test_legacy_tutor_read_goes_to_aws_admin_prefix_only_on_missing(self):
        storage = storages["tutor_qualifications"]
        with patch.object(S3Storage, "_open", side_effect=[FileNotFoundError, ContentFile(b"archived")]) as opened:
            with storage.open(LEGACY_TUTOR_KEY, "rb") as document:
                self.assertEqual(document.read(), b"archived")
            self.assertEqual(opened.call_count, 2)
        denial = ClientError({"Error": {"Code": "403"}}, "HeadObject")
        with patch.object(AwsPrimaryStorage, "_open", side_effect=denial) as opened, self.assertRaises(ClientError):
            storage.open(LEGACY_TUTOR_KEY, "rb")
        opened.assert_called_once_with(LEGACY_TUTOR_KEY, "rb")

    @override_settings(STORAGES=configuration())
    def test_legacy_cms_prefix_and_expected_aws_bucket_owner(self):
        storage = storages["default"]
        assert isinstance(storage, AwsPrimaryStorage)
        self.assertEqual(storage.location, "django-admin/cms")
        self.assertEqual(storage.get_object_parameters("guide.pdf")["ExpectedBucketOwner"], "110156539003")

    def test_unknown_projects_and_partial_aws_credentials_fail_closed(self):
        with self.assertRaises(RuntimeError):
            configuration(project="unrelated-project")
        with self.assertRaises(RuntimeError):
            configuration(secret_key="")
