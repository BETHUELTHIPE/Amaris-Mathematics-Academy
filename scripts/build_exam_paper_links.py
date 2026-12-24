"""Refresh frontend/lib/exam-papers.json from the official DBE past-paper pages.

Stores links only. DBE reserves copyright, so no paper is copied. Run by hand when DBE adds a sitting:
    python scripts/build_exam_paper_links.py            # rebuild the links
    python scripts/build_exam_paper_links.py --check    # also confirm each link serves a document
"""

import argparse
import datetime
import html
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

CATALOGUE = Path(__file__).resolve().parents[1] / "frontend/lib/exam-papers.json"
HOST = "www.education.gov.za"
GRADES = {"Grade 10": "Grade10Exams.aspx", "Grade 11": "Grade11Exams.aspx"}
GRADE_BASE = f"https://{HOST}/Curriculum/NationalSeniorCertificate(NSC)Examinations/"
SECTION = re.compile(r"(Mathematics|Mathematical Literacy)(?::\s*(20\d\d))?")
LINK = re.compile(r'ctlTitle_\d+"[^>]*href="([^"]*)"[^>]*>([^<]*)')

# DBE published a different paper behind these labels (opened and read on 2026-12-24).
# Keyed by file and page section, because the same file is correct in its own section.
WRONG_FILES = {
    ("KLYyQ2fFlgE=", "12680"),  # Grade 12 Mathematical Literacy P2 Nov 2023 Afrikaans is really Mathematics P2
    ("JgrkNz0gw2o=", "10985"),  # Grade 12 Mathematical Literacy memo 2 Nov 2022 is really the Afrikaans question paper
    ("KWeHqRBXx_U=", "8657"),  # Grade 10 Mathematics P1 2018 Afrikaans is really Grade 11 P1 2017
}


def fetch(url, first_bytes=None):
    headers = {"User-Agent": "Mozilla/5.0 (link checker)"}
    if first_bytes:
        headers["Range"] = f"bytes=0-{first_bytes - 1}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
        return response.read(first_bytes) if first_bytes else response.read(), response


def clean_link(href):
    """An https link to DBE without the forced-download flag, or None."""
    parts = urlsplit(urljoin(f"https://{HOST}/", html.unescape(href)))
    if parts.hostname != HOST:
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k != "forcedownload"])
    return parts._replace(scheme="https", query=query).geturl()


def add_document(papers, subject, title, url):
    number = re.search(r"[12]", title)
    if not number or not url:
        raise ValueError(f"Unrecognised document: {subject} / {title}")
    kind = (
        "memo"
        if "memo" in title.lower()
        else "insert"
        if re.search("addendum|answer ?book", title, re.I)
        else "question"
    )
    languages = [name for name in ("English", "Afrikaans") if name in title]
    # DBE leaves the language out of a title only when one memorandum covers both.
    if not languages and kind != "memo":
        raise ValueError(f"No language given: {subject} / {title}")
    for language in languages or ("English", "Afrikaans"):
        key = (subject, language, int(number[0]))
        paper = papers.setdefault(
            key,
            {
                "subject": subject,
                "language": language,
                "paper": key[2],
                "question": None,
                "memo": None,
                "insert": None,
            },
        )
        if paper[kind]:
            raise ValueError(f"Two documents for {key} {kind}")
        query = dict(parse_qsl(urlsplit(url).query))
        if (query.get("fileticket"), query.get("mid")) not in WRONG_FILES:
            paper[kind] = url


def sections(page):
    """Yield (subject, year or None, papers) for each mathematics block on a DBE page."""
    for block in re.split(r'(?=<h2[^>]*>\s*<span id="dnn_ctr)', page)[1:]:
        heading = html.unescape(re.sub(r"<[^>]+>", "", block.split("</h2>")[0])).strip()
        match = SECTION.fullmatch(heading)
        if not match:
            continue
        papers = {}
        for href, title in LINK.findall(block):
            add_document(papers, match[1], html.unescape(title), clean_link(href))
        yield match[1], match[2] and int(match[2]), [papers[key] for key in sorted(papers)]


def page_text(url):
    return fetch(url)[0].decode("utf-8", errors="replace")


def build():
    catalogue = json.loads(CATALOGUE.read_text())
    sessions = [row for row in catalogue["sessions"] if row["level"] == "Grade 12"]
    with ThreadPoolExecutor(3) as pool:
        for row, page in zip(sessions, pool.map(page_text, [row["url"] for row in sessions]), strict=True):
            row["papers"] = [paper for _, _, papers in sections(page) for paper in papers]
    for level, name in GRADES.items():
        rows = [
            {
                "curriculum": "caps",
                "level": level,
                "year": year,
                "sitting": "Common paper",
                "note": "",
                "url": GRADE_BASE + name,
                "papers": papers,
            }
            for _, year, papers in sections(page_text(GRADE_BASE + name))
        ]
        sessions += sorted(rows, key=lambda row: -row["year"])
    if not all(row["papers"] for row in sessions):
        raise ValueError("A page returned no mathematics papers; its layout may have changed")
    catalogue["sessions"] = sessions
    catalogue["checked_on"] = datetime.date.today().isoformat()
    CATALOGUE.write_text(json.dumps(catalogue, indent=1, ensure_ascii=False) + "\n")
    return sessions


def check(url):
    try:
        body, response = fetch(url, 1024)
        size = response.headers.get("Content-Range", "").rpartition("/")[2] or response.headers.get("Content-Length")
        return url, body.startswith((b"%PDF-", b"PK")), int(size or 0), response.url
    except (OSError, ValueError) as exc:
        return url, False, 0, str(exc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    sessions = build()
    links = sorted({p[k] for s in sessions for p in s["papers"] for k in ("question", "memo", "insert") if p[k]})
    print(f"{len(sessions)} sittings, {len(links)} documents")
    if args.check:
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(check, links))
        for url, ok, size, target in results:
            print("ok " if ok else "BAD", size, url, target)
        if not all(result[1] for result in results):
            raise SystemExit("Some links did not return a PDF or Word document")


if __name__ == "__main__":
    main()
