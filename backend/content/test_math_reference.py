import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from .math_reference import build_index, find_references


class CurriculumReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.catalog = self.root / "catalog.json"
        self.hashes = self.root / "approved.json"
        self.index = self.root / "reference.sqlite"
        self.edition = "caps-mathematics-11-en-learner-epub"
        self.book = self.root / f"{self.edition}.epub"
        self.metadata = {
            "id": self.edition,
            "use": "corpus_candidate",
            "license": "CC-BY-3.0",
            "license_url": "https://creativecommons.org/licenses/by/3.0/",
            "format": "epub",
            "curriculum": "caps",
            "publisher": "Siyavula",
            "source": "https://www.siyavula.com/read",
            "grade": 11,
            "subject": "mathematics",
            "language": "en",
            "title": "Synthetic maths fixture",
            "asset": "https://www.siyavula.com/downloads/books/maths/Fixture_CC-BY.epub",
        }
        self.write_catalog()
        with ZipFile(self.book, "w") as f:
            f.writestr("mimetype", "application/epub+zip")
            f.writestr(
                "OEBPS/probability.xhtml",
                "<html><head><title>metadata</title></head><body>"
                "<script>Hidden script command words</script>"
                "<h1>Probability of outcomes</h1><p>Count the equally likely outcomes.</p>"
                "</body></html>",
            )
        self.hashes.write_text(json.dumps({self.edition: hashlib.sha256(self.book.read_bytes()).hexdigest()}))

    def write_catalog(self):
        self.catalog.write_text(json.dumps({"schema_version": 1, "books": [self.metadata]}))

    def build(self):
        return build_index(self.catalog, self.hashes, self.root, self.index)

    def query(self, **override):
        return find_references(
            self.index,
            **(
                {
                    "curriculum": "caps",
                    "grade": 11,
                    "subject": "mathematics",
                    "language": "en",
                    "topic": "probability outcomes",
                }
                | override
            ),
        )

    def test_exact_scoping_attribution_and_script_exclusion(self):
        self.assertEqual(self.build(), {self.edition: 1})
        (result,) = self.query()
        self.assertEqual(result["edition"], self.edition)
        self.assertEqual(result["section"], "probability.xhtml")
        self.assertEqual(result["url"], self.metadata["asset"])
        self.assertIn("equally likely", result["excerpt"])
        self.assertNotIn("Hidden script", result["excerpt"])
        for mismatch in (
            dict(grade=12),
            dict(subject="mathematical-literacy"),
            dict(language="af"),
            dict(curriculum="ncv"),
        ):
            self.assertEqual(self.query(**mismatch), [])

    def test_invalid_match_syntax_is_treated_as_text(self):
        self.build()
        self.assertEqual(self.query(topic="*; -- []"), [])
        self.assertEqual(len(self.query(topic='Probability"*; ((())) #')), 1)

    def test_no_derivatives_editions_cannot_be_accidentally_allowlisted(self):
        self.metadata["license"] = "CC-BY-ND-3.0"
        self.write_catalog()
        with self.assertRaisesRegex(ValueError, "explicitly permitted"):
            self.build()
        self.assertFalse(self.index.exists())

    def test_mismatched_hash_leaves_previous_index_intact(self):
        self.build()
        baseline = self.index.read_bytes()
        self.hashes.write_text(json.dumps({self.edition: "c" * 64}))
        with self.assertRaisesRegex(ValueError, "Unreviewed edition"):
            self.build()
        self.assertEqual(self.index.read_bytes(), baseline)
        self.assertFalse(self.index.with_suffix(".sqlite.new").exists())

    def test_unverified_edition_host_rejected(self):
        self.metadata["asset"] = self.metadata["asset"].replace("www.siyavula.com", "lookalike.example")
        self.write_catalog()
        with self.assertRaisesRegex(ValueError, "explicitly permitted"):
            self.build()
