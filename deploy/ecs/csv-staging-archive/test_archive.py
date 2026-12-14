import base64
import hashlib
import io
import unittest
from unittest.mock import Mock

from archive import MAX_BYTES, BackupError, process

CFG = {"SOURCE": "fixture-source", "ARCHIVE": "fixture-archive", "TOPIC": "fixture-topic", "ACCOUNT": "110156539003"}
DATA = b"test_column\nsynthetic-only\n"


class S3Error(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


def event(key="csv-canary/synthetic.csv", version="source-test-v1", bucket=CFG["SOURCE"]):
    return {"Records": [{
        "eventSource": "aws:s3", "awsRegion": "eu-north-1", "eventName": "ObjectCreated:Put",
        "s3": {"bucket": {"name": bucket}, "object": {"key": key, "versionId": version}},
    }]}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.s3 = Mock()
        self.sns = Mock()
        self.s3.get_object.side_effect = lambda **_: {
            "Body": io.BytesIO(DATA), "VersionId": "source-test-v1", "ContentLength": len(DATA),
        }
        self.s3.head_object.return_value = {
            "VersionId": "archive-v1", "ServerSideEncryption": "AES256", "ContentLength": len(DATA),
            "ChecksumSHA256": base64.b64encode(hashlib.sha256(DATA).digest()).decode(),
        }

    def test_success_reads_exact_version_and_preserves_bytes(self):
        self.assertEqual(process(event(), self.s3, self.sns, CFG), {"backed_up": 1})
        self.assertEqual(self.s3.get_object.call_args.kwargs["VersionId"], "source-test-v1")
        put = self.s3.put_object.call_args.kwargs
        self.assertEqual(put["Body"], DATA)
        self.assertEqual(put["IfNoneMatch"], "*")
        self.assertEqual(put["ServerSideEncryption"], "AES256")
        self.assertNotIn("synthetic.csv", self.sns.publish.call_args.kwargs["Message"])

    def test_replay_verifies_existing_copy_and_never_overwrites(self):
        process(event(), self.s3, self.sns, CFG)
        first = self.s3.put_object.call_args.kwargs
        self.s3.put_object.side_effect = S3Error("PreconditionFailed")
        self.assertEqual(process(event(), self.s3, self.sns, CFG), {"backed_up": 1})
        self.assertEqual(first, self.s3.put_object.call_args.kwargs)
        self.assertEqual(self.s3.head_object.call_count, 2)

    def test_safe_failure_before_s3_creation(self):
        result = process({
            "kind": "django-csv-upload-failed", "reference": "a" * 32, "reason": "storage_unavailable",
            "untrusted_detail": "sensitive contents",
        }, self.s3, self.sns, CFG)
        self.assertEqual(result["failures"], 1)
        self.assertIn("could not save", self.sns.publish.call_args.kwargs["Message"])
        self.assertNotIn("sensitive contents", self.sns.publish.call_args.kwargs["Message"])
        self.s3.get_object.assert_not_called()

    def test_wrong_bucket_or_prefix_or_missing_version_never_publishes(self):
        for conditional in (event(bucket=CFG["ARCHIVE"]), event("elsewhere/synthetic.csv"),
                            event("csv-canary/synthetic.xlsx"), event(version="null")):
            self.assertEqual(process(conditional, self.s3, self.sns, CFG), {"backed_up": 0})
        self.s3.get_object.assert_not_called()
        self.sns.publish.assert_not_called()

    def test_bad_checksum_alerts_failure_never_success(self):
        self.s3.head_object.return_value["ChecksumSHA256"] = "wrong"
        with self.assertRaises(BackupError):
            process(event(), self.s3, self.sns, CFG)
        self.assertIn("backup failed", self.sns.publish.call_args.kwargs["Subject"])
        self.assertNotIn("backed up", self.sns.publish.call_args.kwargs["Subject"])

    def test_oversize_alerts_without_reading_or_archiving(self):
        body = Mock()
        self.s3.get_object.side_effect = None
        self.s3.get_object.return_value = {"Body": body, "ContentLength": MAX_BYTES + 1}
        self.assertEqual(process(event(), self.s3, self.sns, CFG), {"backed_up": 0})
        body.read.assert_not_called()
        body.close.assert_called_once()
        self.s3.put_object.assert_not_called()
        self.assertIn("32 MiB", self.sns.publish.call_args.kwargs["Message"])

    def test_invalid_failure_reference_cannot_relay_text(self):
        with self.assertRaises(ValueError):
            process({"kind": "django-csv-upload-failed", "reference": "untrusted", "reason": "plaintext"},
                    self.s3, self.sns, CFG)
        self.sns.publish.assert_not_called()
