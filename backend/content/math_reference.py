"""Offline, allowlisted curriculum references. No network or student data."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from html.parser import HTMLParser
from pathlib import Path
from zipfile import ZipFile

BOOK_BYTES = 160_000_000
ENTRY_BYTES = 2_000_000
TOTAL_HTML_BYTES = 35_000_000
WORDS = re.compile(r"[^\W_]+", re.UNICODE)
ID = re.compile(r"[a-z][a-z0-9_-]{1,90}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
EDITION = re.compile(
    r"https://www\.siyavula\.com/downloads/books/[a-z-]+/[A-Za-z0-9_-]+_CC-BY\.epub(?:\?download=1)?\Z"
)
SKIP = {"style", "script", "svg", "head", "nav", "iframe", "object"}
BLOCK = {"h1", "h2", "h3", "p", "li", "section", "div", "br", "tr"}


class EbookText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []

    def handle_starttag(self, name, attrs):
        if name in SKIP:
            self.hidden.append(name)
        elif not self.hidden:
            if name in BLOCK:
                self.parts.append("\n\n")
            if name == "img":
                alt = dict(attrs).get("alt", "")
                if alt:
                    self.parts.append(f" {alt[:180]} ")

    def handle_endtag(self, name):
        if self.hidden and self.hidden[-1] == name:
            self.hidden.pop()
        elif not self.hidden and name in BLOCK:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _chunks(text):
    window = []
    length = 0
    for raw in re.split(r"\n\s*\n", text):
        part = " ".join(raw.split())
        if not part or len(WORDS.findall(part)) < 3:
            continue
        for start in range(0, len(part), 640):
            small = part[start : start + 640]
            if length + len(small) > 1100 and window:
                yield "\n".join(window)
                window, length = [], 0
            window.append(small)
            length += len(small) + 1
    if window:
        yield "\n".join(window)


def _permitted(row):
    return (
        row.get("use") == "corpus_candidate"
        and row.get("license") == "CC-BY-3.0"
        and row.get("license_url") == "https://creativecommons.org/licenses/by/3.0/"
        and row.get("format") == "epub"
        and row.get("curriculum") == "caps"
        and row.get("publisher") == "Siyavula"
        and row.get("source") == "https://www.siyavula.com/read"
        and row.get("grade") in (10, 11, 12)
        and row.get("subject") in ("mathematics", "mathematical-literacy", "mathematical_literacy")
        and row.get("language") in ("en", "af")
        and EDITION.fullmatch(row.get("asset", ""))
    )


def build_index(catalog, approved, directory, output):
    """All supplied reviewed hashes must match; leave existing index intact on error."""
    rows = json.loads(Path(catalog).read_text(encoding="utf-8"))
    hashes = json.loads(Path(approved).read_text(encoding="utf-8"))
    if rows.get("schema_version") != 1 or not isinstance(hashes, dict) or not hashes:
        raise ValueError("Expected source catalog v1 and nonempty edition SHA-256 allowlist")
    indexable = {row["id"]: row for row in rows["books"] if _permitted(row)}
    if any(not ID.fullmatch(key) or key not in indexable or not HASH.fullmatch(value) for key, value in hashes.items()):
        raise ValueError("Allowlist entry does not match an explicitly permitted edition")
    output = Path(output).absolute()
    temp = output.with_name(output.name + ".new")
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    counts = {}
    try:
        with sqlite3.connect(temp) as db:
            db.execute(
                "CREATE VIRTUAL TABLE refs USING fts5(body, edition UNINDEXED, title UNINDEXED, url UNINDEXED, "
                "license_url UNINDEXED, section UNINDEXED, grade UNINDEXED, subject UNINDEXED, language "
                "UNINDEXED)"
            )
            for key, digest in sorted(hashes.items()):
                row = indexable[key]
                book = Path(directory) / f"{key}.epub"
                if not book.is_file() or book.stat().st_size > BOOK_BYTES:
                    raise ValueError(f"Missing or oversized edition: {key}")
                with book.open("rb") as binary:
                    if hashlib.file_digest(binary, "sha256").hexdigest() != digest:
                        raise ValueError(f"Unreviewed edition bytes: {key}")
                entries = set()
                n = 0
                with ZipFile(book) as epub:
                    if epub.getinfo("mimetype").file_size != 20 or epub.read("mimetype") != b"application/epub+zip":
                        raise ValueError(f"Invalid EPUB: {key}")
                    files = [i for i in epub.infolist() if i.filename.lower().endswith((".html", ".xhtml", ".htm"))]
                    if not files or len(files) > 500 or sum(i.file_size for i in files) > TOTAL_HTML_BYTES:
                        raise ValueError(f"EPUB text expansion limit exceeded: {key}")
                    for part in files:
                        if part.filename in entries or part.file_size > ENTRY_BYTES:
                            raise ValueError(f"Invalid EPUB text member: {key}")
                        entries.add(part.filename)
                        parser = EbookText()
                        parser.feed(epub.read(part).decode("utf-8", errors="replace"))
                        parser.close()
                        section = Path(part.filename).name[:150]
                        for body in _chunks("".join(parser.parts)):
                            db.execute(
                                "INSERT INTO refs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                (
                                    body,
                                    key,
                                    row["title"],
                                    row["asset"],
                                    row["license_url"],
                                    section,
                                    row["grade"],
                                    row["subject"].replace("_", "-"),
                                    row["language"],
                                ),
                            )
                            n += 1
                if n == 0:
                    raise ValueError(f"No extractable text for edition: {key}")
                counts[key] = n
            db.commit()
        os.replace(temp, output)
    finally:
        temp.unlink(missing_ok=True)
    return counts


def find_references(index, *, curriculum, grade, subject, language, topic):
    """Bounded, read-only matches for the exact curriculum/grade/subject/language."""
    if curriculum != "caps" or grade not in (10, 11, 12) or language not in ("en", "af"):
        return []
    if subject not in ("mathematics", "mathematical-literacy"):
        return []
    words = list(dict.fromkeys(w.casefold() for w in WORDS.findall(topic[:160]) if 3 <= len(w) <= 36))[:8]
    if not words:
        return []
    uri = Path(index).absolute().as_uri() + "?mode=ro&immutable=1"
    with sqlite3.connect(uri, uri=True) as db:
        records = db.execute(
            """SELECT edition,title,url,license_url,section,body FROM refs
            WHERE refs MATCH ? AND grade=? AND subject=? AND language=?
            ORDER BY rank LIMIT 3""",
            (" OR ".join(f'"{word}"' for word in words), grade, subject, language),
        ).fetchall()
    return [
        dict(zip(("edition", "title", "url", "license_url", "section", "excerpt"), row, strict=True)) for row in records
    ]


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("catalog")
    cli.add_argument("approved_hashes")
    cli.add_argument("epub_directory")
    cli.add_argument("output_index")
    args = cli.parse_args()
    print(json.dumps(build_index(args.catalog, args.approved_hashes, args.epub_directory, args.output_index), indent=2))
