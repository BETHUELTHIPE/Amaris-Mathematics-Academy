"""Add many draft courses to the catalogue from one spreadsheet."""

import csv
import io
import re
import zipfile
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.contrib.admin.models import ADDITION, LogEntry
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.text import slugify
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.worksheet.datavalidation import DataValidation

from .models import Course, CourseCategory
from .student_curriculum import COURSE_CURRICULA, COURSE_LEVELS, course_enrolment_open

MAX_ROWS = 500
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_COLUMNS = 30
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Column heading, course field, whether it must be filled in, and the note on the template's help sheet.
COLUMNS = (
    ("Title", "title", True, "The course name. Each course needs its own title."),
    ("Category", "category", True, "The group the course belongs to, for example Grade 12 Mathematics."),
    ("Curriculum", "curriculum", True, "Choose from the list, so that students can enrol."),
    ("Level", "academic_level", True, "Choose from the list, so that students can enrol."),
    ("Price", "price", True, "In rand, for example 950 or 950.00."),
    ("Short description", "short_description", True, "Shown on the course card. Up to 300 characters."),
    ("Full description", "description", True, "The full text about the course."),
    ("Outcomes", "outcomes", False, "What students will achieve. Put a semicolon (;) between them."),
    ("Hours", "estimated_hours", False, "Estimated hours of study, as a whole number."),
)
FIELD_LABELS = {field: label for label, field, _required, _note in COLUMNS} | {"slug": "Title"}


def _choices(labels):
    choices = {label.casefold(): label for label in labels}
    # The website writes the TVET levels both ways.
    choices |= {key.replace("ncv", "nc(v)"): label for key, label in choices.items()}
    choices |= {key.replace("nc(v)", "ncv"): label for key, label in choices.items()}
    return choices


CURRICULUM_CHOICES = _choices(COURSE_CURRICULA)
LEVEL_CHOICES = _choices(COURSE_LEVELS)


class SpreadsheetError(Exception):
    """The file as a whole cannot be read."""


class CourseUploadForm(forms.Form):
    file = forms.FileField(
        label="Spreadsheet", widget=forms.ClearableFileInput(attrs={"accept": ".xlsx,.csv"}), help_text="Up to 5 MB."
    )
    add_categories = forms.BooleanField(
        label="Add the categories that are not in the admin yet", required=False, initial=True
    )

    def clean_file(self):
        file = self.cleaned_data["file"]
        if not file.name.lower().endswith((".xlsx", ".csv")):
            raise ValidationError("Choose an Excel (.xlsx) or CSV file.")
        if file.size > MAX_FILE_BYTES:
            raise ValidationError("This file is larger than 5 MB.")
        return file


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).replace("\xa0", " ").strip()


def _csv_rows(content):
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")  # What Excel on Windows writes.
    heading = text.partition("\n")[0]
    # Excel separates with semicolons where the comma is the decimal sign, as in South Africa.
    delimiter = max(",;\t", key=heading.count)
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            yield [_text(value) for value in row[:MAX_COLUMNS]]
    except csv.Error as exc:
        raise SpreadsheetError("This CSV file could not be read.") from exc


def _xlsx_rows(content):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
                raise SpreadsheetError("This Excel file holds too much data. Copy only the courses into a new file.")
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sheet = workbook["Courses"] if "Courses" in workbook.sheetnames else workbook.worksheets[0]
        for row in sheet.iter_rows(max_col=MAX_COLUMNS, values_only=True):
            yield [_text(value) for value in row]
    except SpreadsheetError:
        raise
    except Exception as exc:  # openpyxl raises many kinds of error for a damaged file.
        raise SpreadsheetError("This Excel file could not be read. Save it again as .xlsx and retry.") from exc


def read_rows(name, content):
    """The filled-in rows, as (row number, {course field: text})."""
    rows = _csv_rows(content) if name.lower().endswith(".csv") else _xlsx_rows(content)
    headings = [heading.casefold().rstrip(" *") for heading in next(rows, [])]
    missing = [label for label, _field, required, _note in COLUMNS if required and label.casefold() not in headings]
    if missing:
        raise SpreadsheetError(f"The first row must hold the column headings. Missing: {', '.join(missing)}.")
    positions = {
        field: headings.index(label.casefold()) for label, field, *_ in COLUMNS if label.casefold() in headings
    }
    found = []
    for number, row in enumerate(rows, start=2):
        values = {field: row[at] if at < len(row) else "" for field, at in positions.items()}
        if not any(values.values()):
            continue
        if len(found) == MAX_ROWS:
            raise SpreadsheetError(f"This file has more than {MAX_ROWS} courses. Split it into smaller files.")
        found.append((number, values))
    if not found:
        raise SpreadsheetError("This file has no courses under its headings.")
    return found


def parse_price(text):
    """Accept R950, 1 250,50 and 1,250.50."""
    number = re.sub(r"^R|\s", "", text, flags=re.IGNORECASE)
    if "." not in number and re.search(r",\d{1,2}$", number):
        number = number.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", number):
        number = number.replace(",", "")
    try:
        price = Decimal(number)
    except InvalidOperation:
        price = None
    if price is None or not price.is_finite():
        raise ValidationError({"price": f"“{text}” is not an amount."})
    return price


def new_category(name, taken):
    base = slugify(name)[:110].strip("-") or "category"
    slug, number = base, 2
    while slug in taken:
        slug, number = f"{base}-{number}", number + 1
    taken.add(slug)
    return CourseCategory(name=name, slug=slug)


def build_courses(rows, *, add_categories=False):
    """Return (courses, problems). The courses are valid drafts only when there are no problems.

    With add_categories, a course may hold a new category that is not saved yet.
    """
    categories = {category.name.casefold(): category for category in CourseCategory.objects.all()}
    names = ", ".join(category.name for category in categories.values()) or "none yet, so add one in the admin first"
    category_slugs = {category.slug for category in categories.values()}
    courses, problems, seen = [], [], {}
    for number, values in rows:

        def report(field, message, number=number):
            problems.append(f"Row {number}, {FIELD_LABELS.get(field, field)}: {message}")

        blank = [field for _label, field, required, _note in COLUMNS if required and not values.get(field)]
        for field in blank:
            report(field, "this must be filled in.")

        category = categories.get(values["category"].casefold())
        if values["category"] and not category:
            if not add_categories:
                report("category", f"“{values['category']}” is not a category. Use one of: {names}.")
            elif len(values["category"]) > 100:
                report("category", "use up to 100 characters.")
            else:
                category = categories[values["category"].casefold()] = new_category(values["category"], category_slugs)

        curriculum = CURRICULUM_CHOICES.get(values["curriculum"].casefold())
        if values["curriculum"] and not curriculum:
            report("curriculum", f"“{values['curriculum']}” is not offered. Use one of: {', '.join(COURSE_CURRICULA)}.")
        level = LEVEL_CHOICES.get(values["academic_level"].casefold())
        if values["academic_level"] and not level:
            report(
                "academic_level",
                f"“{values['academic_level']}” is not offered. Use one of: {', '.join(COURSE_LEVELS)}.",
            )
        if curriculum and level and not course_enrolment_open(curriculum, level):
            report("academic_level", f"{curriculum} students do not register with {level}.")

        course = Course(
            category=category,
            title=values["title"],
            slug=slugify(values["title"])[:200].strip("-"),
            curriculum=curriculum or "",
            academic_level=level or "",
            short_description=values["short_description"],
            description=values["description"],
            outcomes=[item.strip() for item in re.split(r"[;\n]", values.get("outcomes", "")) if item.strip()],
            status=Course.Status.DRAFT,
        )
        checked = {*blank, "category", "curriculum", "academic_level"}
        if values["price"]:
            try:
                course.price = parse_price(values["price"])
            except ValidationError as exc:
                report("price", exc.messages[0])
                checked.add("price")
        hours = values.get("estimated_hours", "")
        if hours.isdecimal():
            course.estimated_hours = int(hours)
        elif hours:
            report("estimated_hours", f"“{hours}” is not a whole number.")
        if not values["title"]:
            checked.add("slug")
        elif not course.slug:
            report("title", "use at least one letter or number.")
            checked.add("slug")
        elif course.slug in seen:
            report("title", f"“{course.title}” is also in row {seen[course.slug]}.")
            checked.add("slug")
        else:
            seen[course.slug] = number
        try:
            course.clean_fields(exclude=checked)
        except ValidationError as exc:
            for field, errors in exc.message_dict.items():
                report(field, " ".join(errors))
        courses.append((number, course))

    taken = set(Course.objects.filter(slug__in=seen).values_list("slug", flat=True))
    for number, course in courses:
        if course.slug in taken and seen[course.slug] == number:
            problems.append(f"Row {number}, Title: a course called “{course.title}” already exists.")
    return [course for _number, course in courses], problems


def template_workbook():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Courses"
    sheet.append([label for label, *_ in COLUMNS])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = 40 if "description" in str(cell.value) else 24
    sheet.freeze_panes = "A2"

    help_sheet = workbook.create_sheet("How to fill in")
    for label, _field, required, note in (("Column", "", None, "What to enter"), *COLUMNS):
        needed = "Needed?" if required is None else "Yes" if required else "Optional"
        help_sheet.append([label, needed, note])
    for column, width in (("A", 20), ("B", 12), ("C", 70)):
        help_sheet.column_dimensions[column].width = width

    lists = workbook.create_sheet("Lists")
    categories = tuple(CourseCategory.objects.values_list("name", flat=True))
    for source, target, options in (("A", "B", categories), ("B", "C", COURSE_CURRICULA), ("C", "D", COURSE_LEVELS)):
        for number, option in enumerate(options, start=1):
            cell = lists[f"{source}{number}"]
            cell.value = option
            cell.data_type = "s"  # Never a formula, even when a category name starts with "=".
        if options:
            choice = DataValidation(type="list", formula1=f"Lists!${source}$1:${source}${len(options)}")
            choice.showErrorMessage = False  # The upload explains what is wrong with other values.
            sheet.add_data_validation(choice)
            choice.add(f"{target}2:{target}{MAX_ROWS + 1}")
    lists.sheet_state = "hidden"
    return workbook


class CourseUploadAdminMixin:
    def get_urls(self):
        view = self.admin_site.admin_view
        return [
            path("upload/", view(self.upload_courses), name="content_course_upload"),
            path("upload/template/", view(self.upload_template), name="content_course_upload_template"),
            *super().get_urls(),
        ]

    def upload_template(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        response = HttpResponse(content_type=XLSX_TYPE)
        response["Content-Disposition"] = 'attachment; filename="amaris-courses.xlsx"'
        template_workbook().save(response)
        return response

    def upload_courses(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        form = CourseUploadForm(request.POST or None, request.FILES or None)
        if not request.user.has_perm("content.add_coursecategory"):
            del form.fields["add_categories"]
        problems = []
        if request.method == "POST" and form.is_valid():
            file = form.cleaned_data["file"]
            try:
                courses, problems = build_courses(
                    read_rows(file.name, file.read()), add_categories=form.cleaned_data.get("add_categories", False)
                )
            except SpreadsheetError as exc:
                problems = [str(exc)]
            if not problems:
                categories = list({c.category.slug: c.category for c in courses if c.category._state.adding}.values())
                with transaction.atomic():
                    CourseCategory.objects.bulk_create(categories)
                    if categories:
                        LogEntry.objects.log_actions(request.user.pk, categories, ADDITION, "Added from a spreadsheet.")
                    for course in courses:
                        course.category = course.category  # Copies the id a new category has just been given.
                    # Drafts are not public, so the website's saved pages need no clearing here.
                    courses = Course.objects.bulk_create(courses)
                    LogEntry.objects.log_actions(request.user.pk, courses, ADDITION, "Added from a spreadsheet.")
                if categories:
                    names = ", ".join(category.name for category in categories)
                    self.message_user(request, f"New categories added: {names}.", messages.SUCCESS)
                self.message_user(
                    request,
                    f"Added {len(courses)} course(s) as drafts. Tick them and choose "
                    "“Publish selected courses now” to show them on the website.",
                    messages.SUCCESS,
                )
                return HttpResponseRedirect(reverse("admin:content_course_changelist") + "?status__exact=draft")
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Add many courses from a spreadsheet",
            "form": form,
            "problems": problems,
            "max_rows": MAX_ROWS,
        }
        return TemplateResponse(request, "admin/content/course/upload.html", context)
