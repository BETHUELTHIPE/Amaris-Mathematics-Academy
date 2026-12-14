"""Pinned, repeatable imports for public South African institution reference data."""

import csv
import hashlib
import re
import subprocess
import unicodedata
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.db import connection, transaction
from openpyxl import load_workbook

from .models import DirectoryEntry, ExamBody, Province, Sector

DBE_URL = "https://www.education.gov.za/LinkClick.aspx?fileticket=cF64WfdfGD0%3D&mid=14616&portalid=0&tabid=466"
DBE_SHA = "bd6f9588c4b1224e69a1e74841432276211f39aaf1e938145d968e7ed198f9bf"
DHET_ROSTER = (
    "https://www.dhet.gov.za/regionaloffices/educational-institutions/"
    "technical-vocational-education-and-training-colleges-tvet-colleges.html"
)
DHET_CODES = "https://dhetwebapps.dhet.gov.za/TECHNICA%20Documents/TVETMISProviderCodeList20230324.pdf"
DHET_CET = "https://www.gov.za/sites/default/files/gcis_document/202512/53766gon6895.pdf"
TVET_ROSTER_SHA = "d6d7298696642323a5a401b45f3f4e9b2ea5e9c89a717961d7503ce091496f17"
TVET_CODES_SHA = "5745ae47b0cb0c0ca0f18379ea5e5a02dcc4503bc7e57b458ad54659b7843ff2"
CET_GAZETTE_SHA = "b00f332f57d4f616f166ff61eba5340963fbc61c00bd6a0a140e40d1b54e15b7"
SCHOOLS_FIELDS = {
    "NatEmis",
    "DataYear",
    "Official_Institution_Name",
    "Town_City",
    "Suburb",
    "Province",
    "Sector",
    "Phase_PED",
    "Status",
}


def text(value):
    normalized = " ".join(str(value or "").split())
    return "" if normalized.casefold() in {"99", "n/a", "none", "null"} else normalized


def province(value):
    key = text(value).casefold().replace("-", " ")
    if key == "gt":
        return Province.GAUTENG
    for code, name in Province.choices:
        if key in {code.casefold(), name.casefold().replace("-", " ")}:
            return code
    raise ValueError(f"Unknown source province: {text(value)[:40]}")


def read_dbe(path):
    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        rows = workbook["National"].values
        headers = tuple(str(x).strip() for x in next(rows))
        if SCHOOLS_FIELDS.difference(headers):
            raise ValueError("This is not the supported DBE National Master List schema.")
        positions = {field: headers.index(field) for field in SCHOOLS_FIELDS}
        for row in rows:
            if not any(row):
                continue
            data = {field: row[pos] for field, pos in positions.items()}
            code = text(data["NatEmis"])
            if not re.fullmatch(r"[0-9]{9}", code) or int(data["DataYear"]) != 2025:
                raise ValueError("Unexpected EMIS or publication year in the DBE file.")
            sector = text(data["Sector"]).upper()
            if sector not in {Sector.PUBLIC, Sector.INDEPENDENT}:
                raise ValueError("An unsupported DBE sector was supplied.")
            status = text(data["Status"]).upper()
            yield {
                "source_key": code,
                "official_identifier": code,
                "name": text(data["Official_Institution_Name"]),
                "town": text(data["Town_City"]),
                "suburb": text(data["Suburb"]),
                "province": province(data["Province"]),
                "sector": sector,
                "exam_body": ExamBody.CAPS if sector == Sector.PUBLIC else "",
                "exam_source": "DEFAULT" if sector == Sector.PUBLIC else "",
                "phase": text(data["Phase_PED"]),
                "status": status,
                "kind": DirectoryEntry.Kind.SCHOOL,
                "claimable": status == "OPEN",
                "source_period": "2025-Q3",
                "source_url": DBE_URL,
            }
    finally:
        workbook.close()


class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.table = self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.cell is not None:
            self.row.append(text(" ".join(self.cell)))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None

    def handle_data(self, value):
        if self.cell is not None:
            self.cell.append(value)


def normalized_name(value):
    ascii_text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    ascii_text = re.sub(r"\b(tvet|fet|college|for)\b", "", ascii_text)
    return re.sub(r"[^a-z0-9]", "", ascii_text)


def pdf_text(path):
    return subprocess.run(
        ["pdftotext", "-layout", str(path), "-"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        encoding="utf-8",
    ).stdout


def tvet_codes(path):
    source = pdf_text(path)
    if "PARENT_PROVIDER_CODE" not in source or "PROVIDER_NAME" not in source:
        raise ValueError("This is not the DHET TVETMIS provider code register.")
    rows = re.findall(r"^[ \t]*([A-Za-z0-9]+) +\d+ +([A-Za-z0-9]+) +\d+ +(.*?)(?: {2,}|$)", source, re.M)
    if len({row[1] for row in rows}) != len(rows):
        raise ValueError("Duplicate provider code in the DHET register.")
    parents = {normalized_name(name.split(" - ")[0]): code for parent, code, name in rows if parent == code}
    if "coastalkzn" in parents and "coastal" not in parents:
        # The current DHET KwaZulu-Natal roster calls provider 506 Coastal TVET College.
        parents["coastal"] = parents.pop("coastalkzn")
    return parents, [row for row in rows if row[0] != row[1]]


def read_tvet_colleges(roster, codes):
    parser = Tables()
    parser.feed(roster.read_text(encoding="utf-8-sig"))
    tables = [t for t in parser.tables if t and t[0] and t[0][0].casefold() == "college name"]
    if len(tables) != 1:
        raise ValueError("The official DHET TVET roster table could not be found.")
    parents, campuses = tvet_codes(codes)
    area = ""
    coverage = set()
    for row in tables[0][1:]:
        if len(row) == 1:
            area = province(row[0])
            continue
        if len(row) != 6 or not area:
            raise ValueError("Unrecognised row in the TVET college roster.")
        name = row[0]
        canon = normalized_name(name)
        code = parents.get(canon, "")
        if not code:
            raise ValueError(f"Unreconciled public TVET college: {name}")
        if code in coverage:
            raise ValueError("A DHET college provider code is repeated in the roster.")
        coverage.add(code)
        yield {
            "source_key": code,
            "official_identifier": code,
            "name": name,
            "town": "",
            "province": area,
            "sector": Sector.TVET,
            "exam_body": ExamBody.NCV,
            "exam_source": "DHET",
            "status": "LISTED",
            "kind": DirectoryEntry.Kind.COLLEGE,
            "claimable": False,
            "source_url": DHET_ROSTER,
            "source_period": "2026-12-14",
        }
    if len(coverage) != 50 or len(parents) != 50:
        raise ValueError("The roster/provider register does not have 50 distinctly identified colleges.")
    # Campus completeness is not inferred from the older provider registry.
    if len(campuses) < 250:
        raise ValueError("Unrecognised TVETMIS publication.")


def read_cet_colleges(gazette):
    source = pdf_text(gazette)
    if "53766" not in source or "6895" not in source:
        raise ValueError("This is not the published Gazette notice.")
    cut = re.search(r"Colleges namely;(.+?Western Cape CET College\.)", source, re.S)
    north = re.search(r"Council of (Northern Cape Community)\s+Education and Training", source)
    if not cut or not north:
        raise ValueError("The public CET college list could not be recovered from the notice.")
    names = text(cut.group(1)).replace("‑", "-")
    roster = {}
    for code, label in Province.choices:
        if code == Province.NORTHERN_CAPE:
            name = "Northern Cape Community Education and Training College"
        else:
            result = re.search(re.escape(label) + r" CET College", names, re.I)
            if not result:
                raise ValueError(f"Missing CET college for {label}")
            name = result.group(0)
        roster[code] = {
            "source_key": f"college-{code}",
            "name": name,
            "town": "",
            "province": code,
            "sector": Sector.CET,
            "exam_body": ExamBody.CET,
            "exam_source": "DHET",
            "status": "LISTED",
            "kind": DirectoryEntry.Kind.COLLEGE,
            "claimable": False,
            "source_url": DHET_CET,
            "source_period": "2025-12-02",
        }
    return list(roster.values())


@transaction.atomic
def reconcile(source, records, *, commit):
    if not records or len(records) != len({item["source_key"] for item in records}):
        raise ValueError("An empty or duplicate-key snapshot cannot be reconciled.")
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [28117195, sum(source.encode())])
    keys = {record["source_key"] for record in records}
    old = DirectoryEntry.objects.filter(source=source)
    replacements = {}
    if source == "DHET-TVET":
        if any(row.get("official_identifier") != row["source_key"] for row in records):
            raise ValueError("Use the official provider code as the TVET college source key.")
        by_code = {}
        for existing in old.filter(official_identifier__in=keys).only("source_key", "official_identifier", "name"):
            if existing.official_identifier in by_code:
                raise ValueError("Duplicate stored TVET provider code; resolve the conflict before import.")
            by_code[existing.official_identifier] = existing
            if existing.source_key == existing.official_identifier:
                continue
            legacy = hashlib.sha256(normalized_name(existing.name).encode()).hexdigest()[:28]
            if existing.source_key != legacy:
                raise ValueError("Unexpected legacy TVET source key; review the stored record before import.")
            replacements[existing.source_key] = existing.official_identifier
        if old.filter(source_key__in=keys).exclude(official_identifier__in=keys).exists() or any(
            current.source_key in keys and current.source_key != code for code, current in by_code.items()
        ):
            raise ValueError("A stored TVET source key conflicts with an official provider code.")
    missing = list(
        old.filter(present=True).exclude(source_key__in=keys | replacements.keys()).values_list("source_key", flat=True)
    )
    if commit:
        for old_key, new_key in replacements.items():
            old.filter(source_key=old_key).update(source_key=new_key)
        overrides = {
            key: (body, origin)
            for key, body, origin in old.filter(exam_source__in=["ADMIN", "IEB"]).values_list(
                "source_key", "exam_body", "exam_source"
            )
        }
        for row in records:
            if row["source_key"] in overrides:
                row["exam_body"], row["exam_source"] = overrides[row["source_key"]]
        fields = sorted({field for row in records for field in row} - {"source_key"})
        DirectoryEntry.objects.bulk_create(
            [DirectoryEntry(source=source, present=True, **row) for row in records],
            batch_size=500,
            update_conflicts=True,
            unique_fields=("source", "source_key"),
            update_fields=fields + ["present", "updated_at"],
        )
        if missing:
            old.filter(source_key__in=missing).update(present=False)
    return Counter((item["sector"], item["kind"]) for item in records), sorted(missing)


def public_source(url, hosts):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in hosts or parts.username or parts.password:
        raise ValueError("Use a direct official publication URL.")
    return url


def vetted_campuses(path, provider_path, publication, period):
    """Read an audited export of a current DHET roster, join only codes in its provider register."""
    publication = public_source(
        publication, {"www.dhet.gov.za", "dhet.gov.za", "dhetwebapps.dhet.gov.za", "www.gov.za"}
    )
    if not re.fullmatch(r"20(?:2[5-9]|[3-9][0-9])-\d{2}-\d{2}", period):
        raise ValueError("Provide the reviewed current DHET publication date (2025 or newer).")
    _, registry = tvet_codes(provider_path)
    registry = {code: (parent, label) for parent, code, label in registry}
    parents = {
        row.official_identifier: row
        for row in DirectoryEntry.objects.filter(
            source="DHET-TVET",
            kind=DirectoryEntry.Kind.COLLEGE,
            present=True,
        )
    }
    if len(parents) != 50:
        raise ValueError("First load the reconciled 50-college roster.")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        table = csv.DictReader(handle)
        if set(table.fieldnames or ()) != {
            "provider_code",
            "parent_provider_code",
            "name",
            "town",
            "province",
            "status",
        }:
            raise ValueError("The audited campus export has an unexpected header.")
        for row in table:
            code, parent = text(row["provider_code"]), text(row["parent_provider_code"])
            if code not in registry or parent not in parents or parent != registry[code][0]:
                raise ValueError("A campus is missing from the selected provider register or names the wrong parent.")
            name = text(row["name"])
            if not name or re.search(r"(central office|head office|headquarters)", name, re.I):
                raise ValueError("A campus claim must not be an administrative office.")
            status = text(row["status"]).upper()
            yield {
                "source_key": code,
                "official_identifier": code,
                "name": name,
                "town": text(row["town"]),
                "province": province(row["province"]),
                "sector": Sector.TVET,
                "exam_body": ExamBody.NCV,
                "exam_source": "DHET",
                "status": status,
                "kind": DirectoryEntry.Kind.CAMPUS,
                "parent_id": parents[parent].pk,
                "claimable": status in {"OPEN", "ACTIVE"},
                "source_url": publication,
                "source_period": period,
            }


@transaction.atomic
def reconcile_ieb(path, publication, *, commit):
    public_source(publication, {"www.ieb.co.za", "ieb.co.za"})
    with path.open(encoding="utf-8-sig", newline="") as handle:
        table = csv.DictReader(handle)
        if "NatEmis" not in (table.fieldnames or ()):
            raise ValueError("The IEB export must contain a verified NatEmis column.")
        supplied = [text(row["NatEmis"]) for row in table]
    if not supplied or len(supplied) != len(set(supplied)) or not all(re.fullmatch(r"[0-9]{9}", x) for x in supplied):
        raise ValueError("Invalid or duplicate EMIS values in the IEB export.")
    base = DirectoryEntry.objects.filter(source="DBE", present=True)
    matching = base.filter(source_key__in=supplied)
    unknown = sorted(set(supplied) - set(matching.values_list("source_key", flat=True)))
    removed = list(base.filter(exam_source="IEB").exclude(source_key__in=supplied).values_list("source_key", flat=True))
    if commit and not unknown:
        matching.exclude(exam_source="ADMIN").update(exam_body=ExamBody.IEB, exam_source="IEB")
    return len(supplied) - len(unknown), unknown, sorted(removed)
