"""The schools and TVET colleges that students can pick, and the search through them.

The list is built by scripts/build_school_list.py from the Department of Basic Education's published list.
"""

import csv
import gzip
import re
import unicodedata
from pathlib import Path

SCHOOLS_FILE = Path(__file__).with_name("data") / "schools" / "schools.csv.gz"
# Learners say "high school" where the official name says "secondary school", so these never rule a school out.
COMMON_WORDS = frozenset(
    (
        "high",
        "school",
        "secondary",
        "senior",
        "junior",
        "college",
        "tvet",
        "the",
        "of",
        "skool",
        "hoerskool",
        "hs",
        "ss",
    )
)
FIELDS = ("name", "province", "district", "town", "sector")


def plain(text):
    """Small letters without accents or signs: Hoërskool D.F. Malan becomes hoerskool df malan."""
    letters = unicodedata.normalize("NFKD", text.casefold())
    letters = "".join(c for c in letters if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"[.'’]", "", letters)).split())


def school_search_text(*parts):
    return " ".join(filter(None, map(plain, parts)))[:460]


def search_words(query):
    """The words a school must have. Common words count only when there is nothing else to go on."""
    words = plain(query).split()[:8]
    return [word for word in words if word not in COMMON_WORDS] or words


def load_schools(model, using=None):
    """Add new schools and refresh known ones. Schools that left the list stay as they are."""
    with gzip.open(SCHOOLS_FILE, "rt", encoding="utf-8", newline="") as source:
        rows = [
            model(**row, search_text=school_search_text(row["name"], row["town"], row["district"]))
            for row in csv.DictReader(source)
        ]
    model.objects.using(using).bulk_create(
        rows,
        batch_size=1000,
        update_conflicts=True,
        unique_fields=("code",),
        update_fields=(*FIELDS, "search_text"),
    )
    return len(rows)
