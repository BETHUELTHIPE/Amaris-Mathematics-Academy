import unittest
from unittest.mock import patch

from smoke import check, validated_origin


class SmokeTests(unittest.TestCase):
    def test_rejects_staging_and_untrusted_urls(self):
        for url in ("https://staging.example.com", "http://cms.example.com",
                    "https://51.20.206.175", "https://user@cms.example.com", "https://cms.example.com/path"):
            with self.assertRaises(ValueError):
                validated_origin(url)
        self.assertEqual(validated_origin("https://cms.example.com/"), "https://cms.example.com")

    def test_blocks_exposed_draft(self):
        with patch("smoke.request", return_value=(200, {"Content-Type": "application/json"},
                   b'[{"title":"Example","media":[{"id":7}]}]')):
            with self.assertRaisesRegex(ValueError, "unpublished"):
                check("https://cms.example.com", 7, [], None)

    def test_published_video_passes_only_with_private_ranged_storage(self):
        b = "approved-production-media"
        with patch("smoke.request", side_effect=[
            (200, {"Content-Type":"application/json"}, b'[{"title":"Example","media":[{"id":8}]}]'),
            (404, {}, b""), (403, {}, b""), (404, {}, b""),
            (302, {"Location":f"https://{b}.s3.eu-north-1.amazonaws.com/video.mp4?X-Amz-Signature=TEST",
                   "Cache-Control":"private, no-store"}, b""),
            (206, {}, b"."*64), (403, {}, b""),
        ]):
            self.assertEqual(check("https://cms.example.com", 7, [8], b), 1)

    def test_admin_redirect_fails_closed(self):
        with patch("smoke.request", side_effect=[
            (200, {"Content-Type":"application/json"}, b"[]"), (302, {"Location":"/login"}, b""),
        ]):
            with self.assertRaisesRegex(ValueError, "non-public"):
                check("https://cms.example.com", 7, [], None)


if __name__ == "__main__":
    unittest.main()
