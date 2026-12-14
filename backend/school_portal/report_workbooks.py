"""Streaming XLSX builders with no credentials, emails or executable Excel cells."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .tutor_csv import TUTOR_CSV_HEADERS, write_row

LOCAL = ZoneInfo("Africa/Johannesburg")
FILENAMES = {
    "students": "students_activity.xlsx",
    "tutors": "tutors_activity.xlsx",
    "tutors-csv": "tutors_activity.csv",
    "summary": "weekly_summary.xlsx",
}
LEGACY_FILENAMES = {kind: name for kind, name in FILENAMES.items() if kind != "tutors-csv"}


def complete_artifact_set(artifacts):
    return set(artifacts) in (set(FILENAMES), set(LEGACY_FILENAMES))


HEADERS = {
    "STUDENT": (
        "Name",
        "Learner ID",
        "Grade",
        "Institution",
        "Event type",
        "Object",
        "Timestamp (SAST)",
        "Duration (seconds)",
        "Score",
        "Result",
    ),
    "TUTOR": (
        "Name",
        "Tutor ID",
        "Students affected",
        "Event type",
        "Object",
        "Timestamp (SAST)",
        "Duration (seconds)",
        "Score",
        "Result",
    ),
}
SCORE_EVENTS = frozenset({"exercise_attempted", "exercise_completed", "assessment_submitted"})


def weekly_period(now, *, friday=None):
    """Return UTC half-open boundaries; Friday is the report day in South Africa."""
    if now.tzinfo is None:
        raise ValueError("Provide a timezone-aware time.")
    local_date = now.astimezone(LOCAL).date()
    if friday is None:
        friday = local_date - timedelta(days=(local_date.weekday() - 4) % 7)
    if type(friday) is not date or friday.weekday() != 4 or friday > local_date:
        raise ValueError("Choose a completed week ending on a South African Friday.")
    start = datetime.combine(friday - timedelta(days=7), time.min, LOCAL)
    end = datetime.combine(friday, time.min, LOCAL)
    return start.astimezone(UTC), end.astimezone(UTC)


@dataclass(frozen=True)
class ReportEvent:
    role: str
    identity: str
    name: str
    event_type: str
    object_label: str
    occurred_at: datetime
    duration: int | None
    score: Decimal | None
    result: str
    grade: str = ""
    institution: str = ""
    students: int | None = None
    first_name: str = ""
    surname: str = ""
    cell: str = ""
    email: str = ""


@dataclass
class Total:
    name: str = ""
    events: Counter = field(default_factory=Counter)
    days: set = field(default_factory=set)
    duration: int = 0
    points: Decimal = Decimal(0)
    scored: int = 0

    def add(self, event):
        self.events[event.event_type] += 1
        self.days.add(event.occurred_at.astimezone(LOCAL).date())
        self.duration += event.duration or 0
        if event.score is not None and event.event_type in SCORE_EVENTS:
            self.points += event.score
            self.scored += 1

    @property
    def average(self):
        return round(self.points / self.scored, 2) if self.scored else None


def _append(sheet, values, *, header=False):
    row = []
    for value in values:
        if isinstance(value, str) or header:
            cell = WriteOnlyCell(sheet, value=value)
            # Database text must stay literal even if it starts with =, +, - or @.
            cell.data_type = "s"
            if header:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="14435C")
                cell.alignment = Alignment(wrap_text=True, vertical="center")
            row.append(cell)
        else:
            row.append(value)
    sheet.append(row)


def _sheet(book, title, headers, widths):
    sheet = book.create_sheet(title)
    sheet.freeze_panes = "A2"
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.row_dimensions[1].height = 28
    _append(sheet, headers, header=True)
    return sheet


def _filters(sheet, columns, rows):
    sheet.auto_filter.ref = f"A1:{get_column_letter(columns)}{rows + 1}"


def _event_values(event):
    core = (
        event.event_type,
        event.object_label,
        event.occurred_at.astimezone(LOCAL).isoformat(timespec="seconds"),
        event.duration,
        event.score,
        event.result,
    )
    if event.role == "STUDENT":
        return event.name, event.identity, event.grade, event.institution, *core
    return event.name, event.identity, event.students, *core


def build_workbooks(current, previous, streams, *, max_rows):
    """Write all files to binary streams; current/previous are single-pass iterables."""
    if not 1 <= max_rows <= 1_048_573:
        raise ValueError("Invalid report row limit.")
    books = {role: Workbook(write_only=True) for role in HEADERS}
    overview = Workbook(write_only=True)
    sheets = {
        role: _sheet(
            books[role],
            role.title() + " activity",
            headers,
            (28, 39, *([15, 35] if role == "STUDENT" else [15]), 23, 28, 29, 16, 12, 20),
        )
        for role, headers in HEADERS.items()
    }
    summary = {role: {} for role in HEADERS}
    prior = {role: {} for role in HEADERS}
    row_counts = Counter()
    try:
        tutor_csv = streams.get("tutors-csv")
        if tutor_csv is not None:
            write_row(tutor_csv, TUTOR_CSV_HEADERS)
        for index, event in enumerate(current, 1):
            if index > max_rows:
                raise ValueError("Current week exceeds configured row limit.")
            values = _event_values(event)
            _append(sheets[event.role], values)
            if event.role == "TUTOR" and tutor_csv is not None:
                write_row(tutor_csv, (event.first_name, event.surname, event.cell, event.email, *values[1:]))
            row_counts[event.role] += 1
            summary[event.role].setdefault(event.identity, Total(name=event.name)).add(event)
        for index, event in enumerate(previous, 1):
            if index > max_rows:
                raise ValueError("Previous week exceeds configured row limit.")
            prior[event.role].setdefault(event.identity, Total(name=event.name)).add(event)
        figures = {}
        for role, sheet in sheets.items():
            _filters(sheet, len(HEADERS[role]), row_counts[role])
            now, before = summary[role], prior[role]
            current_aggregate, prior_aggregate = _combine(now.values()), _combine(before.values())
            figures[role] = {
                "rows": row_counts[role],
                "logins": current_aggregate.events["login"],
                "active_users": len(now),
                "total_seconds": current_aggregate.duration,
            }
            if len(now.keys() | before.keys()) > 1_048_574:
                raise ValueError("Two-week summary exceeds Excel's row limit.")
            event_types = sorted(current_aggregate.events.keys() | prior_aggregate.events.keys())
            headers = (
                "Name",
                "User ID",
                "Logins",
                "Previous logins",
                "Active days / users (total row)",
                "Previous active days / users",
                "Total seconds",
                "Previous total seconds",
                "Average score",
                "Previous average score",
                *[f"{event} (current)" for event in event_types],
                *[f"{event} (previous)" for event in event_types],
            )
            summary_sheet = _sheet(overview, role.title() + "s", headers, (29, 39, *([23] * (len(headers) - 2))))
            _append(
                summary_sheet,
                _summary_row("All users", "", current_aggregate, prior_aggregate, event_types, len(now), len(before)),
            )
            for identity in sorted(now.keys() | before.keys()):
                current_total = now.get(identity) or Total()
                previous_total = before.get(identity) or Total()
                _append(
                    summary_sheet,
                    _summary_row(
                        current_total.name or previous_total.name,
                        identity,
                        current_total,
                        previous_total,
                        event_types,
                        len(current_total.days),
                        len(previous_total.days),
                    ),
                )
            _filters(summary_sheet, len(headers), 1 + len(now.keys() | before.keys()))
        books["STUDENT"].save(streams["students"])
        books["TUTOR"].save(streams["tutors"])
        overview.save(streams["summary"])
        return figures
    finally:
        # openpyxl write-only sheets spool XML; discard unfinished files on failed generation.
        for book in (*books.values(), overview):
            for sheet in book.worksheets:
                if sheet._writer is not None:
                    if not sheet.closed:
                        sheet.close()
                    try:
                        sheet._writer.cleanup()
                    except (FileNotFoundError, ValueError):
                        pass


def _combine(totals):
    aggregate = Total()
    for total in totals:
        aggregate.events.update(total.events)
        aggregate.duration += total.duration
        aggregate.points += total.points
        aggregate.scored += total.scored
    return aggregate


def _summary_row(name, identity, current, previous, event_types, days, prior_days):
    return (
        name,
        identity,
        current.events["login"],
        previous.events["login"],
        days,
        prior_days,
        current.duration,
        previous.duration,
        current.average,
        previous.average,
        *[current.events[event] for event in event_types],
        *[previous.events[event] for event in event_types],
    )
