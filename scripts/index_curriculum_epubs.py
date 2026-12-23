"""Stage candidate reference indexes, never activate unreviewed topic manifests."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from defusedxml import ElementTree as ET

from archive_ieb_curriculum_s3 import plan as ieb_plan
from upload_reviewed_curriculum_s3 import ACCOUNT, existing, guard, inventory, save_metadata

MAX_XML = 12 * 1024**2
MAX_TOTAL_XML = 128 * 1024**2
MAX_RECORDS = 20000
MAX_TEXT = 1800
DC = "{http://purl.org/dc/elements/1.1/}"


def local(tag):
    return tag.rsplit("}", 1)[-1]


def safe_path(base, href):
    u = urlsplit(href)
    path = unquote(u.path)
    if u.scheme or u.netloc or u.query or not path or path.startswith("/") or "\\" in path:
        raise ValueError("External or invalid EPUB resource")
    joined = posixpath.normpath(posixpath.join(base, path))
    if joined == ".." or joined.startswith("../"):
        raise ValueError("EPUB traversal")
    return joined


def clean_text(element):
    return " ".join("".join(element.itertext()).split())


def split_text(text):
    while len(text) > MAX_TEXT:
        cut = text.rfind(" ", 0, MAX_TEXT)
        cut = cut if cut > MAX_TEXT // 2 else MAX_TEXT
        yield text[:cut].strip()
        text = text[cut:].strip()
    if text:
        yield text


def extract(path):
    with zipfile.ZipFile(path) as z:
        if len(z.infolist()) > 30000 or len(set(z.namelist())) != len(z.namelist()):
            raise ValueError("Unsafe EPUB member inventory")
        if z.read("mimetype") != b"application/epub+zip":
            raise ValueError("Not an EPUB")
        total = 0

        def parse(name):
            nonlocal total
            info = z.getinfo(name)
            if info.file_size > MAX_XML or total + info.file_size > MAX_TOTAL_XML:
                raise ValueError("EPUB XML limit")
            total += info.file_size
            return ET.fromstring(z.read(info), forbid_entities=True, forbid_external=True)

        container = parse("META-INF/container.xml")
        roots = [node.attrib["full-path"] for node in container.iter() if local(node.tag) == "rootfile"]
        if len(roots) != 1:
            raise ValueError("Ambiguous EPUB root")
        opf_path = safe_path("", roots[0])
        opf = parse(opf_path)
        authors = sorted({clean_text(n) for n in opf.iter() if n.tag == DC + "creator" and clean_text(n)})
        titles = [clean_text(n) for n in opf.iter() if n.tag == DC + "title" and clean_text(n)]
        if not titles:
            raise ValueError("Embedded title missing")
        items = {n.attrib["id"]: n.attrib for n in opf.iter() if local(n.tag) == "item"}
        spine = [n.attrib["idref"] for n in opf.iter() if local(n.tag) == "itemref"]
        records = []
        for ordinal, itemid in enumerate(spine, 1):
            item = items[itemid]
            if item.get("media-type") not in ("application/xhtml+xml", "text/html"):
                continue
            name = safe_path(posixpath.dirname(opf_path), item["href"])
            doc = parse(name)
            body = next((node for node in doc.iter() if local(node.tag) == "body"), None)
            if body is None:
                continue
            heading = titles[0]
            paragraph = 0
            for node in body.iter():
                tag = local(node.tag)
                if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                    heading = clean_text(node)[:240] or heading
                if tag not in {"p", "li", "dt", "dd"}:
                    continue
                if any(local(child.tag) in {"p", "li", "dt", "dd"} for child in list(node)):
                    continue
                paragraph += 1
                text = clean_text(node)
                if len(text) < 35:
                    continue
                # Equations with complex markup need human review, never assume
                # flattened text preserves mathematical meaning.
                math = any(local(child.tag) in {"math", "img", "svg"} for child in node.iter())
                for chunk, value in enumerate(split_text(text), 1):
                    records.append({"heading": heading, "spine_order": ordinal, "resource": name,
                                    "paragraph": paragraph, "chunk": chunk, "excerpt": value,
                                    "math_markup_requires_review": math})
                    if len(records) > MAX_RECORDS:
                        raise ValueError("Too many EPUB records")
        if not records:
            raise ValueError("No readable textbook sections")
        return {"title": titles[0], "embedded_creators": authors, "records": records}


def candidates():
    caps, _ = inventory()
    _, ieb = ieb_plan()
    return [row for row in caps + ieb if
            (row["license"], row["format"], row["use"], row["kind"]) ==
            ("CC-BY-3.0", "epub", "corpus_candidate", "learner")]


def read_original(client, bucket, row, path):
    digest, size = row["expected_sha256"], row["expected_bytes"]
    if not existing(client, bucket, row["object_key"], digest, size):
        raise RuntimeError("Original missing")
    response = client.get_object(Bucket=bucket, Key=row["object_key"], ExpectedBucketOwner=ACCOUNT)
    h, count = hashlib.sha256(), 0
    body = response["Body"]
    try:
        with path.open("wb") as target:
            for chunk in body.iter_chunks(1024**2):
                count += len(chunk)
                if count > size:
                    raise ValueError("Unexpected original size")
                h.update(chunk)
                target.write(chunk)
    finally:
        body.close()
    if count != size or h.hexdigest() != digest:
        raise ValueError("Original integrity failure")


def build_index(client, bucket, row, parsed):
    scope = row["object_key"].split("/textbooks/", 1)[0]
    provenance = {
        "source_key": row["object_key"], "sha256": row["expected_sha256"],
        "title": parsed["title"], "publisher": row["publisher"],
        "embedded_creators": parsed["embedded_creators"], "source": row["asset"],
        "license": row["license"], "license_url": row["license_url"],
        "changes": "Text extracted and segmented; original unchanged.",
        "alignment": ("IEB supplementary only; SAG alignment pending" if row["curriculum"] == "ieb"
                     else "NC(V) supplementary only; map each section to the level-specific DHET subject-guideline outcome before approval"
                     if row["curriculum"] == "ncv" else "CAPS supplementary; official ATP alignment pending"),
    }
    # Batch into bounded immutable objects. No live release pointer.
    refs = []
    records = parsed["records"]
    for offset in range(0, len(records), 250):
        key = save_metadata(client, bucket, scope + "/candidate-index/segments", {
            "schema_version": 1, "scope": scope.removeprefix("curriculum/v1/"),
            "source": provenance, "approved_for_ai": False,
            "records": records[offset:offset+250]})
        refs.append(key)
    save_metadata(client, bucket, scope + "/candidate-index/inventory", {
        "schema_version": 1, "source": provenance, "segments": refs,
        "records": len(records), "approved_for_ai": False,
        "release_activated": False, "chapter_order_is_official_atp": False})
    return len(records)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--plan", action="store_true")
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    rows = candidates()
    report = {"expected_indexes": len(rows), "verified_indexes": 0, "records": 0,
              "failures": [], "release_activated": False}
    if not args.plan:
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
        client = guard(bucket)
        parsed_by_hash = {}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "original.epub"
            for row in rows:
                try:
                    # Read and verify each curriculum's actual original bytes.
                    read_original(client, bucket, row, path)
                    digest = row["expected_sha256"]
                    if digest not in parsed_by_hash:
                        parsed_by_hash[digest] = extract(path)
                    report["records"] += build_index(client, bucket, row, parsed_by_hash[digest])
                    report["verified_indexes"] += 1
                except Exception as exc:
                    report["failures"].append({"id": row["id"], "curriculum": row["curriculum"],
                                               "error_type": type(exc).__name__})
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))
    return bool(report["failures"])


if __name__ == "__main__":
    raise SystemExit(main())
