import unittest

from upload_reviewed_curriculum_s3 import inventory, scope


class NCVCurriculumArchiveTests(unittest.TestCase):
    def test_all_six_nc_v_scopes_are_separate(self):
        for level in (2, 3, 4):
            for subject in ("mathematics", "mathematical_literacy"):
                row = {"curriculum": "ncv", "level": level, "grade": 10 + (level - 2),
                       "subject": subject, "language": "en"}
                self.assertEqual(scope(row),
                                 f"curriculum/v1/ncv/level-{level}/{subject.replace('_', '-')}/en")

    def test_caps_and_ncv_never_share_a_prefix(self):
        caps = {"curriculum": "caps", "grade": 10, "subject": "mathematics", "language": "en"}
        ncv = {"curriculum": "ncv", "level": 2, "grade": 10, "subject": "mathematics", "language": "en"}
        self.assertNotEqual(scope(caps), scope(ncv))
        self.assertIn("/caps/grade-10/", scope(caps))
        self.assertIn("/ncv/level-2/", scope(ncv))

    def test_every_ncv_book_has_a_verified_checksum_pin(self):
        books, links = inventory()
        ncv = [row for row in books if row["curriculum"] == "ncv"]
        self.assertEqual(len(books), 60)
        self.assertEqual(len(ncv), 24)
        self.assertEqual(len([row for row in ncv if row["format"] == "epub" and row["license"] == "CC-BY-3.0"]), 12)
        self.assertEqual(len([row for row in ncv if row["format"] == "pdf" and row["license"] == "CC-BY-ND-3.0"]), 12)
        self.assertTrue(all(len(row["expected_sha256"]) == 64 and row["expected_bytes"] > 0 for row in ncv))
        self.assertTrue(any(row.get("curriculum") == "ncv" and row.get("kind") == "subject-guideline"
                            for row in links))


if __name__ == "__main__":
    unittest.main()
