"""Build backend/content/data/schools/schools.csv.gz from the official list of schools.

Source: "National" under "EMIS Downloads" on https://www.education.gov.za/Programmes/EMIS/EMISDownloads.aspx
Usage: python scripts/build_school_list.py National.xlsx

Only public facts about a school are kept. The names of principals, phone numbers, email addresses and
other columns of the source are never copied. Primary schools are left out, because the academy serves
Grades 8 to 12, except those whose name shows that they also teach Grades 8 and 9.
"""

import csv
import gzip
import io
import re
import sys
from pathlib import Path

from openpyxl import load_workbook

OUT = Path(__file__).resolve().parents[1] / "backend/content/data/schools/schools.csv.gz"
PROVINCES = {
    "EC": "Eastern Cape",
    "FS": "Free State",
    "GT": "Gauteng",
    "KZN": "KwaZulu-Natal",
    "LP": "Limpopo",
    "MP": "Mpumalanga",
    "NC": "Northern Cape",
    "NW": "North West",
    "WC": "Western Cape",
}
# The 50 public colleges, which teach NC(V). They are not in the list of schools.
TVET_COLLEGES = {
    "Eastern Cape": "Buffalo City, Eastcape Midlands, Ikhala, Ingwe, King Hintsa, King Sabata Dalindyebo, Lovedale, "
    "Port Elizabeth",
    "Free State": "Flavius Mareka, Goldfields, Maluti, Motheo",
    "Gauteng": "Central Johannesburg, Ekurhuleni East, Ekurhuleni West, Sedibeng, South West Gauteng, Tshwane North, "
    "Tshwane South, Western",
    "KwaZulu-Natal": "Coastal, Elangeni, Esayidi, Majuba, Mnambithi, Mthashana, Thekwini, Umfolozi, Umgungundlovu",
    "Limpopo": "Capricorn, Lephalale, Letaba, Mopani South East, Sekhukhune, Vhembe, Waterberg",
    "Mpumalanga": "Ehlanzeni, Gert Sibande, Nkangala",
    "Northern Cape": "Northern Cape Rural, Northern Cape Urban",
    "North West": "Orbit, Taletso, Vuselela",
    "Western Cape": "Boland, College of Cape Town, False Bay, Northlink, South Cape, West Coast",
}
ABOVE_PRIMARY = re.compile(r"SECOND|HIGH|COMBINED|INTERMEDIATE|COLLEGE|ACADEMY|J\W?S\W?S|S\W?S\W?S")
SMALL_WORDS = {"of", "and", "the", "for", "van", "der", "de", "en", "die", "vir"}


def nice(value):
    """BALENI JUNIOR SECONDARY SCHOOL becomes Baleni Junior Secondary School. Initials stay capital."""
    # The source has two damaged letters, and cuts some long names inside a bracket.
    value = str(value or "").replace("\uff8a", "ê").replace("\uff8b", "ë")
    if value.count("(") > value.count(")"):
        value = value[: value.rindex("(")]
    words = []
    for word in value.split():
        lower = word.lower()
        if words and lower in SMALL_WORDS:
            words.append(lower)
        elif "/" in word or "." in word or not re.search(r"[aeiouyêëéèôöóîïû]", lower):
            words.append("St" if lower == "st" else word.upper())
        else:
            words.append("-".join(part[:1].upper() + part[1:] for part in lower.split("-")))
    return " ".join(words)


def place(*values):
    for value in values:
        text = " ".join(str(value or "").split())
        if len(text) > 2 and not any(c.isdigit() for c in text) and text.upper() not in {"UNKNOWN", "NONE"}:
            return nice(text)
    return ""


def schools(path):
    rows = load_workbook(path, read_only=True).worksheets[0].iter_rows(values_only=True)
    names = next(rows)
    for values in rows:
        row = dict(zip(names, values, strict=False))
        name, phase = str(row["Official_Institution_Name"]).upper(), str(row["Phase_PED"]).upper()
        if not str(row["Status"]).upper().endswith("OPEN") or phase == "ECD":
            continue
        if phase == "PRIMARY SCHOOL" and not ABOVE_PRIMARY.search(name):
            continue
        yield (
            str(row["NatEmis"]),
            nice(name)[:160],
            PROVINCES[row["Province"]],
            place(row["EIDistrict"])[:120],
            place(row["Town_City"], row["Suburb"], row["Township_Village"], row["LMunName"])[:120],
            str(row["Sector"]).lower(),
        )


def main(path):
    rows = sorted(schools(path))
    for province, names in TVET_COLLEGES.items():
        for name in names.split(", "):
            full = f"{name} TVET College" if not name.startswith("College") else f"{name} (TVET)"
            rows.append((f"tvet-{name.lower().replace(' ', '-')}", full, province, "", "", "tvet"))
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(("code", "name", "province", "district", "town", "sector"))
    writer.writerows(rows)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(gzip.compress(text.getvalue().encode(), mtime=0))
    print(f"{len(rows)} schools and colleges, {OUT.stat().st_size} bytes")


if __name__ == "__main__":
    main(sys.argv[1])
