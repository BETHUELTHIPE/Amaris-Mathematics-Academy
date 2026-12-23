#!/usr/bin/env python3
"""Download only the reviewed open books, not the separate reference links."""
import argparse
import hashlib
import json
import os
import re
import tempfile
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

MAX_BYTES = 200 * 1024 * 1024
CHUNK = 256 * 1024
RIGHTS = {
    ("CC-BY-3.0", "epub", "corpus_candidate"),
    ("CC-BY-ND-3.0", "pdf", "unaltered_copy_only"),
}


def book_url(url, file_format):
    p = urlsplit(url)
    if (
        p.scheme != "https"
        or p.netloc != "www.siyavula.com"
        or (p.query and (p.path, p.query) != (
            "/downloads/books/maths-lit/Gr10_MathsLit_Learner_Eng_CC-BY.epub", "download=1"
        ))
        or p.fragment
        or not re.fullmatch(
            rf"/downloads/books/(?:maths|maths-lit)/[A-Za-z0-9_-]+\.{file_format}", p.path
        )
    ):
        raise ValueError("unapproved book URL")
    return url


def read_books(catalog, *, corpus_only=False):
    if catalog["schema_version"] != 1:
        raise ValueError("unsupported catalog schema")
    seen = set()
    result = []
    for entry in catalog["books"]:
        ident = entry["id"]
        if not re.fullmatch(r"[a-z0-9_-]{1,100}", ident) or ident in seen:
            raise ValueError("invalid or duplicate archive id")
        seen.add(ident)
        license_id, file_format, use = (entry[k] for k in ("license", "format", "use"))
        if (license_id, file_format, use) not in RIGHTS or entry["publisher"] != "Siyavula":
            raise ValueError("unapproved archive licence or origin")
        book_url(entry["asset"], file_format)
        if not corpus_only or use == "corpus_candidate":
            result.append(entry)
    return result


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download(entry, out):
    file_format = entry["format"]
    opener = urllib.request.build_opener(NoRedirect())
    sha = hashlib.sha256()
    byte_count = 0
    destination = out / f'{entry["id"]}.{file_format}'
    fd, temp_path = tempfile.mkstemp(prefix=".partial-", dir=out)
    try:
        request = urllib.request.Request(
            book_url(entry["asset"], file_format),
            headers={"User-Agent": "Amaris-reviewed-OER-archive/1.0"},
        )
        with os.fdopen(fd, "wb") as target, opener.open(request, timeout=75) as response:
            if response.status != 200:
                raise ValueError("unexpected download status")
            expected = response.headers.get("Content-Length")
            if expected and not 0 < int(expected) <= MAX_BYTES:
                raise ValueError("unexpected content length")
            while chunk := response.read(CHUNK):
                if byte_count == 0 and not chunk.startswith(b"%PDF-" if file_format == "pdf" else b"PK\x03\x04"):
                    raise ValueError("file signature did not match catalog")
                byte_count += len(chunk)
                if byte_count > MAX_BYTES:
                    raise ValueError("asset exceeds archive size limit")
                sha.update(chunk)
                target.write(chunk)
            if not byte_count or expected and byte_count != int(expected):
                raise ValueError("truncated or empty download")
        if file_format == "epub":
            with zipfile.ZipFile(temp_path) as archive:
                info = archive.getinfo("mimetype")
                if info.file_size != 20 or archive.read(info) != b"application/epub+zip":
                    raise ValueError("file is not an EPUB")
                archive.getinfo("META-INF/container.xml")
        else:
            with open(temp_path, "rb") as staged:
                staged.seek(-min(4096, byte_count), os.SEEK_END)
                if b"%%EOF" not in staged.read():
                    raise ValueError("PDF end marker missing")
        if entry.get("expected_sha256") and sha.hexdigest() != entry["expected_sha256"]:
            raise ValueError("download checksum did not match reviewed edition")
        if entry.get("expected_bytes") and byte_count != entry["expected_bytes"]:
            raise ValueError("download size did not match reviewed edition")
        os.replace(temp_path, destination)
    finally:
        Path(temp_path).unlink(missing_ok=True)
    return {**entry, "file": destination.name, "bytes": byte_count, "sha256": sha.hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--corpus-only", action="store_true")
    args = parser.parse_args()
    books = read_books(json.loads(args.catalog.read_text()), corpus_only=args.corpus_only)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    results = {"verified": [], "failed": []}
    with ThreadPoolExecutor(max_workers=4) as executor:
        pending = [(entry, executor.submit(download, entry, args.output)) for entry in books]
        for entry, future in pending:
            try:
                results["verified"].append(future.result())
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
                results["failed"].append({"id": entry["id"], "error": str(exc)})
    with tempfile.NamedTemporaryFile(mode="w", dir=args.output, delete=False) as report:
        json.dump(results, report, indent=2)
        report.write("\n")
    os.replace(report.name, args.output / "archive-verification.json")
    print(f'Verified {len(results["verified"])} / {len(books)} books')
    for failure in results["failed"]:
        print(f'{failure["id"]}: {failure["error"]}')
    return bool(results["failed"])


if __name__ == "__main__":
    raise SystemExit(main())
