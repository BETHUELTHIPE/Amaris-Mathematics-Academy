"""Machine-readable Amaris tutor export. Letterhead belongs in the email."""

import csv
import io
import re

TUTOR_CSV_HEADERS = (
    "NAME",
    "SURNAME",
    "CELL",
    "EMAIL",
    "TUTOR ID",
    "STUDENTS AFFECTED",
    "EVENT",
    "OBJECT",
    "TIMESTAMP (SAST)",
    "DURATION (SECONDS)",
    "SCORE",
    "RESULT",
)


def csv_cell(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        return value
    value = value.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def normalized_cell(value):
    value = str(value or "").strip()
    if re.fullmatch(r"(?:0|\+27)[1-9][0-9]{8}", value):
        return "0" + value[3:] if value.startswith("+27") else value
    return ""


def write_row(stream, values):
    text = io.StringIO(newline="")
    csv.writer(text).writerow([csv_cell(value) for value in values])
    stream.write(text.getvalue().encode("utf-8"))
