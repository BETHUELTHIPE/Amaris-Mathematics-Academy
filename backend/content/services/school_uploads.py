"""A school uploads its learners in one Excel file, and each learner gets a student number and an email to sign in.

The email holds a private link and never a password: the learner chooses their own. Their sign-in is made at that
moment, so nobody has an account they did not open. The school still sees no progress until the learner agrees.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
import uuid
import zipfile
from datetime import timedelta
from smtplib import SMTPRecipientsRefused
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.worksheet.datavalidation import DataValidation

from content.models import StudentRecord, register_number
from content.school_account_models import SchoolAccount, SchoolLearner
from content.student_curriculum import CURRICULUM_CHOICES, valid_scope

from .official_letterhead import official_letterhead_email
from .school_accounts import MAX_LEARNERS, SchoolAccountError, clean, clean_email

MAX_ROWS = 2000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_PROBLEMS = 30
LINK_DAYS = 30
MAX_TRIES = 5
MAX_EMAILS = 5  # For one learner, so that nobody can use the button to flood an address.
PER_RUN = 25

CURRICULA = {"CAPS": "caps", "IEB": "ieb", "NCV": "ncv"}
LEVELS = (*(f"Grade {n}" for n in range(8, 13)), *(f"NCV Level {n}" for n in range(2, 5)))
# Heading, field, other headings that schools use, and the note in the sheet we give them.
COLUMNS = (
    ("First name", "first_name", ("name", "names", "first names"), "As on the school's register."),
    ("Surname", "last_name", ("last name", "family name"), "As on the school's register."),
    ("Email", "email", ("email address", "e-mail"), "The learner's own address. Each learner needs a different one."),
    ("Curriculum", "curriculum", (), "CAPS or IEB for Grades 8 to 12, or NCV for Levels 2 to 4."),
    ("Grade or level", "level", ("grade", "level", "grade/level"), "Grade 8 to Grade 12, or NCV Level 2 to 4."),
    ("Class", "class_name", ("class name",), "Optional, for example 10B."),
)


class UploadProblems(Exception):
    """What is wrong with the file, one sentence for each fault. Nothing was saved."""

    def __init__(self, problems: list[str]):
        super().__init__(problems[0])
        self.problems = problems[:MAX_PROBLEMS]
        if len(problems) > MAX_PROBLEMS:
            self.problems.append(f"There are {len(problems) - MAX_PROBLEMS} more faults like these.")


def uploads_ready() -> bool:
    """Learners can only choose a password where the website may make sign-ins."""
    return bool(settings.SUPABASE_URL and settings.SUPABASE_SECRET_KEY)


# Reading the file


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())


def _curriculum(text: str) -> str:
    words = re.sub(r"[^A-Z ]", "", text.upper()).split()
    return next((key for label, key in CURRICULA.items() if label in words), "")


def _level(text: str, curriculum: str) -> str:
    """Grade 10, Gr 10, 10, Level 2, L2 and NC(V) 2 are all understood."""
    numbers = re.findall(r"\d+", text)
    if len(numbers) != 1:
        return ""
    level = f"NCV Level {int(numbers[0])}" if curriculum == "ncv" else f"Grade {int(numbers[0])}"
    other_kind = r"\bL(EVEL)?\b" if curriculum != "ncv" else r"\bGR(ADE)?\b"
    if re.search(other_kind, re.sub(r"\d", " ", text.upper())):
        return ""
    return level if level in LEVELS and valid_scope(curriculum, level) else ""


def _sheets(name: str, content: bytes):
    if name.lower().endswith(".csv"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", errors="replace")  # What Excel on Windows writes.
        heading = text.partition("\n")[0]
        try:
            yield "", list(csv.reader(io.StringIO(text, newline=""), delimiter=max(",;\t", key=heading.count)))
        except csv.Error as exc:
            raise UploadProblems(["This file could not be read. Save it as an Excel file (.xlsx)."]) from exc
        return
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
                raise UploadProblems(["This file holds too much. Copy only the learners into a new file."])
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        for sheet in book.worksheets:
            yield sheet.title, list(sheet.iter_rows(max_col=30, max_row=MAX_ROWS * 2, values_only=True))
    except UploadProblems:
        raise
    except Exception as exc:  # openpyxl raises many kinds of error for a damaged file.
        raise UploadProblems(["This file could not be read. Save it again as an Excel file (.xlsx)."]) from exc


def read_learners(name: str, content: bytes) -> list[dict]:
    """Every learner in the file, or UploadProblems. A school may use one sheet, or one for each grade."""
    learners: list[dict] = []
    problems: list[str] = []
    seen: dict[str, str] = {}
    found_headings = False
    for title, rows in _sheets(name, content):
        headings = [_text(cell).casefold().rstrip(" *") for cell in (rows[0] if rows else ())]
        places = {
            field: next((headings.index(word) for word in (label.casefold(), *others) if word in headings), None)
            for label, field, others, _ in COLUMNS
        }
        if places["email"] is None or places["first_name"] is None:
            continue  # Another sheet, such as our notes on how to fill it in.
        found_headings = True
        for number, row in enumerate(rows[1:], 2):
            cells = {field: _text(row[at]) if at is not None and at < len(row) else "" for field, at in places.items()}
            if not (cells["first_name"] or cells["last_name"] or cells["email"]):
                continue
            at = f"{title}, row {number}" if title else f"Row {number}"
            # A sheet called "Grade 10 CAPS" says it for all its learners.
            curriculum = _curriculum(cells["curriculum"] or title)
            level = _level(cells["level"] or title, curriculum)
            email = clean_email(cells["email"])
            if len(cells["first_name"]) < 2 or len(cells["last_name"]) < 2:
                problems.append(f"{at}: write the first name and the surname.")
            if email is None:
                problems.append(f"{at}: “{cells['email'][:60]}” is not a correct email address.")
            elif email in seen:
                problems.append(f"{at}: {email} is also used in {seen[email]}. Each learner needs their own address.")
            else:
                seen[email] = at
            if not curriculum:
                problems.append(f"{at}: write CAPS, IEB or NCV as the curriculum.")
            elif not level:
                what = "NCV Level 2, 3 or 4" if curriculum == "ncv" else "a grade from Grade 8 to Grade 12"
                problems.append(f"{at}: write {what}.")
            learners.append(
                {
                    "email": email or "",
                    "name": clean(f"{cells['first_name'][:80]} {cells['last_name'][:80]}", 160),
                    "first_name": cells["first_name"][:80],
                    "last_name": cells["last_name"][:80],
                    "curriculum": curriculum,
                    "academic_level": level,
                    "class_name": cells["class_name"][:40],
                }
            )
    if not found_headings:
        problems = ["The first row must hold the headings First name, Surname, Email, Curriculum and Grade or level."]
    elif not learners:
        problems = ["There are no learners under the headings."]
    elif len(learners) > MAX_ROWS:
        problems = [f"This file has more than {MAX_ROWS} learners. Split it into smaller files."]
    if problems:
        raise UploadProblems(problems)
    return learners


def template(school: str) -> Workbook:
    """The sheet for one school, with its name in every row. The reader ignores that column, so a sheet without it
    works too, and learners always join the school that uploads the file."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Learners"
    sheet.append(["School", *(label for label, *_ in COLUMNS)])
    for _ in range(MAX_ROWS):
        sheet.append([school])
    for cell, width in zip(sheet[1], (min(60, max(22, len(school) + 2)), 22, 22, 34, 14, 18, 12), strict=True):
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = "A2"
    for column, options in (("E", tuple(CURRICULA)), ("F", LEVELS)):
        choice = DataValidation(type="list", formula1=f'"{",".join(options)}"', allow_blank=True)
        choice.error = f"Choose one of: {', '.join(options)}"
        sheet.add_data_validation(choice)
        choice.add(f"{column}2:{column}{MAX_ROWS + 1}")
    notes = book.create_sheet("How to fill in")
    notes.append(["Column", "What to write"])
    notes.append(["School", "Your school's name is already there. Learners join the school that uploads the file."])
    for label, _, _, note in COLUMNS:
        notes.append([label, note])
    notes.append([])
    notes.append(["", "Write one learner in each row, with all grades on one sheet or a sheet for each grade."])
    notes.column_dimensions["A"].width, notes.column_dimensions["B"].width = 18, 90
    for cell in notes[1]:
        cell.font = Font(bold=True)
    return book


# Saving the learners


def _reserve_numbers(count: int) -> list[str]:
    """Student numbers that no other student can get, because the database never uses an id twice."""
    now = timezone.now()
    rows = StudentRecord.objects.bulk_create(
        StudentRecord(supabase_user_id=key, email=f"{key}@reserved.invalid", first_name="-", last_name="-")
        for key in (uuid.uuid4() for _ in range(count))
    )
    StudentRecord.objects.filter(pk__in=[row.pk for row in rows]).delete()
    return [register_number("STU", now, row.pk) for row in rows]


def upload(account: SchoolAccount, rows: list[dict]) -> dict:
    """Save the learners and put an email for each new one in the queue. Uploading again corrects, and sends no copy."""
    if not uploads_ready():
        raise SchoolAccountError("Uploads are not open yet. Use your school's link for now.")
    now = timezone.now()
    typed = {row["email"]: row for row in rows}
    with transaction.atomic():
        SchoolAccount.objects.select_for_update().get(pk=account.pk)
        known = {learner.email: learner for learner in account.learners.filter(email__in=typed)}
        if account.learners.count() + len(typed) - len(known) > MAX_LEARNERS:
            raise SchoolAccountError(f"A school can add up to {MAX_LEARNERS} learners. Contact Amaris to add more.")
        students = set(StudentRecord.objects.filter(email__in=typed).values_list("email", flat=True))
        # Another school may have uploaded the same learner before. They keep one number.
        uploaded = SchoolLearner.objects.filter(email__in=typed).exclude(student_number="")
        numbers = dict(uploaded.values_list("email", "student_number"))
        without = [email for email in typed if email not in students and email not in numbers]
        numbers |= dict(zip(without, _reserve_numbers(len(without)), strict=True))
        queued = 0
        changed = []
        for email, row in typed.items():
            learner = known.get(email) or SchoolLearner(account=account, email=email)
            for name in ("name", "first_name", "last_name", "curriculum", "academic_level", "class_name"):
                setattr(learner, name, row[name] or getattr(learner, name))
            if email not in students:
                learner.student_number = numbers[email]
            if learner.status == SchoolLearner.Status.WAITING and not learner.invite_wanted_at:
                learner.invite_wanted_at = now
                queued += 1
            learner.updated_at = now
            changed.append(learner)
        SchoolLearner.objects.bulk_create([learner for learner in changed if not learner.pk])
        SchoolLearner.objects.bulk_update(
            [learner for learner in changed if learner.pk and learner.email in known],
            [
                "name",
                "first_name",
                "last_name",
                "curriculum",
                "academic_level",
                "class_name",
                "student_number",
                "invite_wanted_at",
                "updated_at",
            ],
            batch_size=500,
        )
    return {"learners": len(typed), "added": len(typed) - len(known), "emails": queued}


def send_again(account: SchoolAccount, learner_id: int) -> None:
    """A new email with a new link, for a learner who lost the first one. The old link stops working."""
    with transaction.atomic():
        learner = account.learners.select_for_update().filter(pk=learner_id).first()
        if learner is None or not learner.invite_wanted_at or learner.status != SchoolLearner.Status.WAITING:
            raise SchoolAccountError("This learner needs no new email.")
        if learner.invited_at is None and learner.invite_tries < MAX_TRIES:
            raise SchoolAccountError("The email to this learner is still waiting to go out.")
        if learner.invites_sent >= MAX_EMAILS:
            raise SchoolAccountError(f"This learner was emailed {MAX_EMAILS} times. Check the address with them.")
        learner.invite_wanted_at, learner.invited_at, learner.invite_tries = timezone.now(), None, 0
        learner.save(update_fields=["invite_wanted_at", "invited_at", "invite_tries", "updated_at"])


# The email


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _send(learner: SchoolLearner) -> str:
    """Email one learner. Returns the hash of the link's secret, or nothing for someone who has an account."""
    school = learner.account.school.name
    site = settings.PUBLIC_SITE_URL.rstrip("/")
    student = StudentRecord.objects.filter(email=learner.email).first()
    if student:
        token = ""
        heading = f"{school} uses Amaris"
        lines = [
            f"Dear {learner.first_name}, {school} added you to its learners on the Amaris Mathematics Academy website.",
            "You already have an account, so sign in with your own password.",
            f"Student number: {student.student_number}",
            f"Sign in with: {learner.email}",
            f"Sign in: {site}/login",
        ]
    else:
        token = secrets.token_urlsafe(32)
        heading = "Your Amaris student account"
        curriculum = dict(CURRICULUM_CHOICES)[learner.curriculum]
        level = learner.academic_level if learner.curriculum == "ncv" else f"{learner.academic_level} {curriculum}"
        lines = [
            f"Dear {learner.first_name}, {school} registered you on the Amaris Mathematics Academy website.",
            f"Student number: {learner.student_number}",
            f"Sign in with: {learner.email}",
            f"Grade or level: {level}",
            f"Choose your password to open your account: {site}/welcome/{token}",
            f"This link is private and works for {LINK_DAYS} days. Do not send it to anyone.",
        ]
    lines += [
        "On your dashboard you decide whether the school may see your progress.",
        f"If you are not a learner at {school}, ignore this email.",
    ]
    message = official_letterhead_email(
        subject=f"{heading} | Amaris", heading=heading, body_lines=lines, to=[learner.email]
    )
    if message.send(fail_silently=False) != 1:
        raise OSError("The mail server did not accept the email.")
    return _hash(token) if token else ""


def waiting_emails():
    return SchoolLearner.objects.filter(
        invited_at=None,
        invite_wanted_at__isnull=False,
        invite_tries__lt=MAX_TRIES,
        status=SchoolLearner.Status.WAITING,
        account__status=SchoolAccount.Status.APPROVED,
    )


def send_waiting_emails() -> int:
    """Send the oldest emails first and stop at the day's limit, so that the website's other emails still go out."""
    today = SchoolLearner.objects.filter(invited_at__gt=timezone.now() - timedelta(days=1)).count()
    room = min(PER_RUN, settings.AMARIS_SCHOOL_EMAILS_PER_DAY - today)
    if room <= 0:
        return 0
    sent = 0
    oldest = waiting_emails().order_by("invite_tries", "invite_wanted_at", "pk").values_list("pk", flat=True)[:room]
    for pk in list(oldest):
        with transaction.atomic():
            learner = (
                waiting_emails()
                .select_for_update(of=("self",), skip_locked=True)
                .select_related("account__school")
                .filter(pk=pk)
                .first()
            )
            if learner is None:
                continue
            learner.invite_tries += 1
            try:
                learner.invite_hash = _send(learner)
            except (SMTPRecipientsRefused, ValueError):
                # This address is wrong. Any other fault is the mail server's: this run ends and the next one retries.
                learner.invite_hash = ""
            else:
                learner.invited_at = timezone.now()
                learner.invites_sent += 1
                sent += 1
            learner.save(update_fields=["invite_tries", "invite_hash", "invited_at", "invites_sent", "updated_at"])
    return sent


# The learner opens the link


def learner_for_link(token: str):
    if not re.fullmatch(r"[\w-]{20,100}", token or "", re.ASCII):
        return SchoolLearner.objects.none()
    return SchoolLearner.objects.select_related("account__school").filter(
        invite_hash=_hash(token),
        invited_at__gt=timezone.now() - timedelta(days=LINK_DAYS),
        account__status=SchoolAccount.Status.APPROVED,
    )


class AccountExists(SchoolAccountError):
    """The learner already registered with this address, for example with Google."""


def _create_sign_in(email: str, password: str, details: dict) -> None:
    key = settings.SUPABASE_SECRET_KEY
    request = Request(
        f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/admin/users",
        # The link was sent only to this address, so opening it proves that the address is theirs.
        data=json.dumps(
            {"email": email, "password": password, "email_confirm": True, "user_metadata": details}
        ).encode(),
        headers={"Authorization": f"Bearer {key}", "apikey": key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10):
            return
    except HTTPError as exc:
        try:
            code = json.loads(exc.read().decode()).get("error_code")
        except (ValueError, AttributeError):
            code = ""
        if code in ("email_exists", "user_already_exists"):
            raise AccountExists("You already have an account. Sign in with your password.") from exc
        if code == "weak_password":
            raise SchoolAccountError("Choose a stronger password, which is not used elsewhere.") from exc
        raise SchoolAccountError("Your account could not be opened. Please try again shortly.") from exc
    except (URLError, OSError) as exc:
        raise SchoolAccountError("Your account could not be opened. Please try again shortly.") from exc


def open_account(token: str, password: str) -> str:
    """Make the learner's sign-in with the password they chose. The link works once. Returns their address."""
    with transaction.atomic():
        learner = learner_for_link(token).select_for_update(of=("self",)).first()
        if learner is None:
            raise SchoolAccountError("This link does not work any more. Ask your school to send it again.")
        school = learner.account.school
        exists = None
        try:
            _create_sign_in(
                learner.email,
                password,
                {
                    "first_name": learner.first_name,
                    "last_name": learner.last_name,
                    "institution": school.name,
                    "school_code": school.code,
                    "curriculum": learner.curriculum,
                    "academic_level": learner.academic_level,
                    "terms_accepted_at": timezone.now().isoformat(),
                },
            )
        except AccountExists as exc:
            exists = exc
        learner.invite_hash, learner.opened_at = "", timezone.now()
        learner.save(update_fields=["invite_hash", "opened_at", "updated_at"])
    if exists:
        raise exists
    return learner.email


def reserved_number(email: str) -> str | None:
    """The number that a school's upload gave this address, for the moment the student registers."""
    number = (
        SchoolLearner.objects.filter(email=email)
        .exclude(student_number="")
        .values_list("student_number", flat=True)
        .first()
    )
    return number if number and not StudentRecord.objects.filter(student_number=number).exists() else None
