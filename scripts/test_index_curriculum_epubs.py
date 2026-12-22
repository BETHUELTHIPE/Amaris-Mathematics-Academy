import tempfile
import unittest
import zipfile
from pathlib import Path

from index_curriculum_epubs import candidates, extract, safe_path, split_text


class CurriculumIndexTests(unittest.TestCase):
    def test_only_reviewed_open_epubs_and_exact_scopes(self):
        rows = candidates()
        self.assertEqual(len(rows), 28)
        self.assertEqual(sum(row["curriculum"] == "ncv" for row in rows), 12)
        self.assertEqual(sum(row["curriculum"] == "ieb" for row in rows), 8)
        self.assertEqual(len({row["object_key"] for row in rows}), 28)
        for row in rows:
            self.assertEqual(row["license"], "CC-BY-3.0")
            self.assertEqual(row["format"], "epub")
            self.assertEqual(row["use"], "corpus_candidate")
            self.assertTrue(row["object_key"].startswith("curriculum/v1/" + row["curriculum"] + "/"))

    def test_external_and_traversal_paths_rejected(self):
        for path in ("https://example.test/x", "../../outside", "/absolute", "%2e%2e/%2e%2e/x", "a%5cb"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                safe_path("OEBPS", path)

    def test_bounded_segmentation(self):
        parts = list(split_text("word " * 1000))
        self.assertTrue(all(0 < len(p) <= 1800 for p in parts))

    def test_real_epub_structure_and_math_review_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.epub"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("mimetype", "application/epub+zip")
                z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>')
                z.writestr("OEBPS/book.opf", '<package xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>Fixture mathematics</dc:title><dc:creator>Fixture author</dc:creator></metadata><manifest><item id="c1" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c1"/></spine></package>')
                z.writestr("OEBPS/chapter.xhtml", '<html><body><h1>Number patterns</h1><p>An arithmetic sequence has a constant difference between successive terms.</p><p>Review the equation <math><mi>x</mi><mo>=</mo><mn>2</mn></math> before using it in a mathematical explanation.</p></body></html>')
            result = extract(path)
            self.assertEqual(result["embedded_creators"], ["Fixture author"])
            self.assertEqual(result["records"][0]["heading"], "Number patterns")
            self.assertFalse(result["records"][0]["math_markup_requires_review"])
            self.assertTrue(result["records"][1]["math_markup_requires_review"])


if __name__ == "__main__":
    unittest.main()
