import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from zipfile import BadZipFile, ZipFile

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from openpyxl import load_workbook

COLUMNS = (
    "first_name",
    "last_name",
    "date_of_birth",
    "grade",
    "learner_email",
    "learner_cell",
    "parent_name",
    "parent_email",
    "parent_cell",
)
MAX_BYTES = 5 * 1024 * 1024
MAX_EXPANDED = 30 * 1024 * 1024
MAX_ROWS = 5000


class UploadFormatError(ValueError):
    pass


def normalize_cell(value):
    value = "".join(value.split())
    if re.fullmatch(r"0[1-9][0-9]{8}", value):
        return "+27" + value[1:]
    if re.fullmatch(r"\+27[1-9][0-9]{8}", value):
        return value
    raise ValueError("invalid_cell")


def is_minor(born, as_of):
    return as_of.year - born.year - ((as_of.month, as_of.day) < (born.month, born.day)) < 18


def _sheet_value(c, position):
    if c.data_type in {"f", "e"}:
        raise UploadFormatError("spreadsheet_formula_or_error")
    v = c.value
    if position == 2 and isinstance(v, datetime):
        if v.time().isoformat() != "00:00:00":
            raise UploadFormatError("invalid_date_value")
        return v.date().isoformat()
    if isinstance(v, bool) or isinstance(v, (date, datetime)):
        raise UploadFormatError("unsupported_cell_value")
    return "" if v is None else str(v)


def xlsx_as_csv(blob):
    try:
        with ZipFile(io.BytesIO(blob)) as archive:
            entries = archive.infolist()
            if len(entries) > 300 or sum(v.file_size for v in entries) > MAX_EXPANDED:
                raise UploadFormatError("expanded_workbook_too_large")
            if any(
                v.flag_bits & 1 or "externallinks/" in v.filename.casefold() or "vbaproject" in v.filename.casefold()
                for v in entries
            ):
                raise UploadFormatError("unsupported_workbook")
        book = load_workbook(io.BytesIO(blob), read_only=True, keep_links=False, data_only=False)
        try:
            if len(book.worksheets) != 1:
                raise UploadFormatError("exactly_one_worksheet_required")
            sheet = book.worksheets[0]
            if int(sheet.max_column or 0) > len(COLUMNS) or int(sheet.max_row or 0) > MAX_ROWS + 1:
                raise UploadFormatError("workbook_outside_limits")
            sheet.reset_dimensions()
            output = io.StringIO(newline="")
            writer = csv.writer(output)
            for number, row in enumerate(sheet.iter_rows(), 1):
                if number > MAX_ROWS + 1 or len(row) > len(COLUMNS):
                    raise UploadFormatError("workbook_outside_limits")
                cells = [_sheet_value(c, position) for position, c in enumerate(row)]
                writer.writerow(cells + [""] * (len(COLUMNS) - len(cells)))
                if output.tell() > MAX_BYTES:
                    raise UploadFormatError("converted_csv_too_large")
        finally:
            book.close()
        return output.getvalue().encode("utf-8")
    except UploadFormatError:
        raise
    except (BadZipFile, ValueError, KeyError, TypeError, OSError, SyntaxError) as exc:
        raise UploadFormatError("invalid_workbook") from exc


@dataclass
class ValidationResult:
    total: int
    rows: list
    errors: list


def validate_csv(blob, *, levels, as_of, existing_emails=(), existing_identities=()):
    grades = {value.casefold(): level for level in levels for value in (level.code, level.label)}
    rows, errors, seen, emails = [], [], set(existing_identities), set(existing_emails)
    total = 0
    try:
        with io.TextIOWrapper(io.BytesIO(blob), encoding="utf-8-sig", newline="") as text:
            reader = csv.reader(text, strict=True)
            if tuple(value.strip() for value in next(reader, [])) != COLUMNS:
                return ValidationResult(0, [], [{"row": 1, "code": "invalid_header"}])
            for raw in reader:
                n = reader.line_num
                if not any(value.strip() for value in raw):
                    continue
                total += 1
                if total > MAX_ROWS:
                    return ValidationResult(total, [], [{"row": n, "code": "too_many_rows"}])
                if len(raw) != len(COLUMNS):
                    errors.append({"row": n, "code": "wrong_column_count"})
                    continue
                row = dict(zip(COLUMNS, (v.strip() for v in raw), strict=True))
                bad = set()
                for field, limit in (("first_name", 100), ("last_name", 100), ("parent_name", 160)):
                    value = row[field]
                    if (field != "parent_name" and not value) or len(value) > limit or any(ord(c) < 32 for c in value):
                        bad.add(f"invalid_{field}")
                raw_date = row["date_of_birth"]
                try:
                    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw_date):
                        raise ValueError("bad_date")
                    born = date.fromisoformat(raw_date)
                    if born > as_of:
                        raise ValueError("future_date")
                except ValueError:
                    born = None
                    bad.add("invalid_date_of_birth")
                level = grades.get(row["grade"].casefold())
                if not level:
                    bad.add("grade_not_active_for_school")
                minor = born is not None and is_minor(born, as_of)
                if minor:
                    for field in ("parent_name", "parent_cell"):
                        if not row[field]:
                            bad.add(f"required_{field}")
                    if not row["parent_email"] and not row["learner_email"]:
                        bad.add("required_parent_or_learner_email")
                elif born is not None and not row["learner_email"]:
                    bad.add("required_learner_email")
                for field in ("learner_cell", "parent_cell"):
                    if row[field]:
                        try:
                            row[field] = normalize_cell(row[field])
                        except ValueError:
                            bad.add(f"invalid_{field}")
                for field in ("learner_email", "parent_email"):
                    row[field] = row[field].casefold()
                    if row[field]:
                        try:
                            validate_email(row[field])
                        except ValidationError:
                            bad.add(f"invalid_{field}")
                identity = (row["first_name"].casefold(), row["last_name"].casefold(), born)
                email = row["learner_email"]
                if identity in seen or (email and email in emails):
                    bad.add("duplicate_learner")
                seen.add(identity)
                if email:
                    emails.add(email)
                if bad:
                    errors.extend({"row": n, "code": code} for code in sorted(bad))
                    continue
                rows.append(
                    {
                        **row,
                        "date_of_birth": born,
                        "grade": level,
                        "minor_on_upload": minor,
                        "learner_email": email or None,
                    }
                )
    except (csv.Error, UnicodeError):
        errors.append({"row": 1, "code": "invalid_csv_encoding_or_structure"})
    if total == 0 and not errors:
        errors.append({"row": 1, "code": "no_learner_rows"})
    return ValidationResult(total, rows, errors)
