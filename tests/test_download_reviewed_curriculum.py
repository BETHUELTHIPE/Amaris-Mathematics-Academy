import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/download_reviewed_curriculum.py"
spec = importlib.util.spec_from_file_location("curriculum_downloader", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CurriculumCatalogTest(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads((ROOT / "docs/curriculum/source-catalog.json").read_text())

    def test_catalogue_has_eight_corpus_editions_and_twenty_eight_intact_editions(self):
        books = module.read_books(self.catalog)
        corpus = module.read_books(self.catalog, corpus_only=True)
        self.assertEqual(len(books), 36)
        self.assertEqual(len(corpus), 8)
        self.assertTrue(all(b["license"] == "CC-BY-3.0" for b in corpus))
        self.assertFalse(any(b["license"] == "CC-BY-ND-3.0" for b in corpus))

    def test_link_only_listing_is_never_a_download(self):
        self.catalog["link_only"] = [{"url": "https://www.education.gov.za/any"}]
        self.assertEqual(len(module.read_books(self.catalog)), 36)

    def test_unapproved_origin_and_path_are_denied(self):
        for url in (
            "http://www.siyavula.com/downloads/books/maths/test.pdf",
            "https://www.siyavula.com.evil/downloads/books/maths/test.pdf",
            "https://www.siyavula.com@elsewhere.com/downloads/books/maths/test.pdf",
            "https://www.siyavula.com/downloads/books/maths/../test.pdf",
            "https://www.siyavula.com/downloads/books/maths/test.pdf?r=true",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "unapproved book URL"):
                module.book_url(url, "pdf")

    def test_cannot_relabel_nd_as_corpus(self):
        self.catalog["books"][0]["use"] = "corpus_candidate"
        with self.assertRaisesRegex(ValueError, "unapproved archive licence"):
            module.read_books(self.catalog)

    def test_duplicate_id_is_denied(self):
        self.catalog["books"].append(self.catalog["books"][0].copy())
        with self.assertRaisesRegex(ValueError, "duplicate"):
            module.read_books(self.catalog)


if __name__ == "__main__":
    unittest.main()
