import hashlib
import io
from unittest.mock import Mock, patch

import archive
import unittest
from test_archive import CFG, DATA, S3Error, event
import test_archive

KEY = "csv-ses-canary/" + "a" * 32 + ".csv"
TEST_CFG = {**CFG, "SES_RECIPIENT": archive.SES_SIMULATOR, "SES_CANARY_KEY": KEY}


class SesTests(unittest.TestCase):
    def setUp(self):
        test_archive.ArchiveTests.setUp(self)
        self.ses = Mock()
        self.ses.send_email.return_value = {"MessageId": "synthetic"}
        get_source = self.s3.get_object.side_effect

        def get(**kwargs):
            if kwargs["Bucket"] == CFG["ARCHIVE"]:
                return {"Body": io.BytesIO(DATA), "ServerSideEncryption": "AES256"}
            return get_source(**kwargs)
        self.s3.get_object.side_effect = get
        patcher = patch.object(archive, "SES_FIXTURE_SHA", hashlib.sha256(DATA).hexdigest())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_disabled_prefix_is_ignored(self):
        self.assertEqual(archive.process(event(KEY), self.s3, self.sns, CFG, self.ses), {"backed_up": 0})
        self.s3.get_object.assert_not_called()
        self.ses.send_email.assert_not_called()

    def test_exact_bytes_only_to_configured_inbox_no_duplicate_sns_success(self):
        archive.process(event(KEY), self.s3, self.sns, TEST_CFG, self.ses)
        args = self.ses.send_email.call_args.kwargs
        self.assertEqual(args["Destination"], {"ToAddresses": [archive.SES_SIMULATOR]})
        (attachment,) = args["Content"]["Simple"]["Attachments"]
        self.assertEqual(attachment["FileName"], archive.SES_FILENAME)
        self.assertEqual(attachment["RawContent"], DATA)
        body = args["Content"]["Simple"]["Body"]
        self.assertIn("Amaris Mathematics Academy", body["Text"]["Data"])
        self.assertIn('alt="Amaris Mathematics Academy logo"', body["Html"]["Data"])
        self.assertIn("27 Tshivhase Street", body["Html"]["Data"])
        self.sns.publish.assert_not_called()
        self.assertTrue(self.s3.put_object.call_args.kwargs["Key"].startswith("ses-claims/"))

    def test_different_canary_key_cannot_send(self):
        self.assertEqual(archive.process(event(KEY), self.s3, self.sns, {**TEST_CFG, 'SES_CANARY_KEY': 'different'}, self.ses), {'backed_up': 0})
        self.ses.send_email.assert_not_called()

    def test_wrong_bytes_refuse_even_with_valid_archive_checksum(self):
        with patch.object(archive, "SES_FIXTURE_SHA", "wrong"):
            self.assertEqual(archive.process(event(KEY), self.s3, self.sns, TEST_CFG, self.ses), {"backed_up": 0})
        self.s3.put_object.assert_not_called()
        self.ses.send_email.assert_not_called()
        self.assertIn("backup failed", self.sns.publish.call_args.kwargs["Subject"])

    def test_unapproved_address_fails_closed(self):
        with self.assertRaises(archive.BackupError):
            archive.process(event(KEY), self.s3, self.sns, {**TEST_CFG, "SES_RECIPIENT": "other@example.test"}, self.ses)
        self.ses.send_email.assert_not_called()

    def test_duplicate_and_ambiguous_result_never_resend(self):
        claimed = set()

        def put(**kwargs):
            if kwargs["Key"].startswith("ses-claims/"):
                if kwargs["Key"] in claimed:
                    raise S3Error("PreconditionFailed")
                claimed.add(kwargs["Key"])

        self.s3.put_object.side_effect = put
        self.ses.send_email.side_effect = TimeoutError("ambiguous")
        with self.assertRaises(archive.BackupError):
            archive.process(event(KEY), self.s3, self.sns, TEST_CFG, self.ses)
        archive.process(event(KEY), self.s3, self.sns, TEST_CFG, self.ses)
        self.ses.send_email.assert_called_once()

    def test_archive_bytes_do_not_match(self):
        get = self.s3.get_object.side_effect

        def changed(**args):
            if args["Bucket"] == CFG["ARCHIVE"]:
                return {"Body": io.BytesIO(b"damaged"), "ServerSideEncryption": "AES256"}
            return get(**args)
        self.s3.get_object.side_effect = changed
        with self.assertRaises(archive.BackupError):
            archive.process(event(KEY), self.s3, self.sns, TEST_CFG, self.ses)
        self.ses.send_email.assert_not_called()
