"""The registers of every student and every tutor, each with their number, and their Excel files."""

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import CharField, Count, IntegerField, OuterRef, Subquery, Value
from django.db.models.functions import Cast, Coalesce, Concat
from django.http import HttpResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from openpyxl import Workbook
from openpyxl.styles import Font

from .admin import EnrollmentInline, PaymentInline, TimeStampedAdmin
from .course_upload import XLSX_TYPE
from .models import Enrollment, LiveClassBooking, School, SchoolTeacher, StudentPastGrade, StudentRecord, TutorRecord
from .payment_models import StudentAlert
from .school_list import school_search_text
from .services.registration import email_number
from .student_curriculum import school_year, valid_scope


def _one_line(value):
    return format_html('<span class="text-nowrap">{}</span>', value) if value else "-"


def _day(moment):
    return _one_line(moment and f"{timezone.localtime(moment):%d %b %Y}")


def _count(rows, field, person="pk"):
    """How many of these rows belong to each person, without multiplying the other counts."""
    counted = rows.filter(**{field: OuterRef(person)}).order_by().values(field).annotate(n=Count("pk")).values("n")
    return Coalesce(Subquery(counted, output_field=IntegerField()), 0)


def _classes():
    return LiveClassBooking.objects.filter(
        status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED)
    )


def _emailed_at(kind):
    key = Concat(Value(f"{kind}-number:"), Cast(OuterRef("pk"), CharField()), output_field=CharField())
    return Subquery(StudentAlert.objects.filter(key=key).values("sent_at")[:1])


class RegisterAdmin(TimeStampedAdmin):
    change_list_template = "admin/content/register_change_list.html"
    actions = ("email_numbers",)
    # Heading and field or method of each column of the Excel file.
    export_columns: tuple[tuple[str, str], ...] = ()

    def has_add_permission(self, request):
        return False

    def get_urls(self):
        name = f"content_{self.model._meta.model_name}_export"
        return [path("excel/", self.admin_site.admin_view(self.export), name=name), *super().get_urls()]

    @admin.display(description="number emailed", ordering="emailed_at")
    def number_emailed(self, person):
        return _day(person.emailed_at)

    @admin.display(description="live classes", ordering="class_count")
    def live_classes(self, person):
        return person.class_count

    def _cell(self, person, field):
        value = getattr(self, field)(person) if hasattr(self, field) else getattr(person, field)
        if hasattr(value, "tzinfo"):
            return timezone.localtime(value).strftime("%Y-%m-%d %H:%M")
        return value

    def export(self, request):
        """The list as it is filtered on the page, as an Excel file."""
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        book = Workbook()
        sheet = book.active
        sheet.title = str(self.model._meta.verbose_name_plural).capitalize()
        sheet.append([heading for heading, _ in self.export_columns])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        for row, person in enumerate(self.get_changelist_instance(request).get_queryset(request), 2):
            for column, (_, field) in enumerate(self.export_columns, 1):
                value = self._cell(person, field)
                cell = sheet.cell(row, column, value)
                if isinstance(value, str):
                    # A name that starts with "=" must stay text and never run as a formula.
                    cell.data_type = "s"
        for column in sheet.columns:
            width = max(len(str(cell.value or "")) for cell in column)
            sheet.column_dimensions[column[0].column_letter].width = min(width + 2, 45)
        response = HttpResponse(content_type=XLSX_TYPE)
        filename = f"amaris-{sheet.title.lower().replace(' ', '-')}-{timezone.localdate()}.xlsx"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "private, no-store"
        book.save(response)
        return response

    @admin.action(permissions=("change",), description="Email selected people their number")
    def email_numbers(self, request, queryset):
        queued = sum(email_number(person, again=True) for person in queryset)
        self.message_user(request, f"{queued} email(s) will go out within a minute.", messages.SUCCESS)


class SchoolProvinceFilter(admin.SimpleListFilter):
    title = "school"
    parameter_name = "school_province"

    def lookups(self, request, model_admin):
        provinces = School.objects.order_by("province").values_list("province", flat=True).distinct()
        return [*((province, province) for province in provinces), ("none", "Not picked from the list")]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        if self.value() == "none":
            return queryset.filter(school=None)
        return queryset.filter(school__province=self.value())


class PastGradeInline(admin.TabularInline):
    model = StudentPastGrade
    extra = 0
    fields = readonly_fields = ("curriculum", "academic_level", "school_year", "created_at")
    can_delete = False
    verbose_name_plural = "earlier grades (courses paid for in them stay open)"

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    """The official list, with how many of our students come from each school."""

    list_display = ("name", "town", "province", "district", "sector", "students", "is_active")
    list_filter = ("province", "sector", "is_active")
    search_fields = ("search_text", "name", "code")
    fields = ("code", "name", "province", "district", "town", "sector", "is_active")
    list_per_page = 50
    show_full_result_count = False

    def get_ordering(self, request):
        # The box that picks a student's school uses this order too, without the count.
        listing = request.resolver_match and request.resolver_match.url_name == "content_school_changelist"
        return ("-student_count", "name") if listing else ("name",)

    def get_queryset(self, request):
        # Counted first, because the usual order of this list needs the count.
        counted = School.objects.annotate(
            student_count=_count(StudentRecord.objects.filter(is_teacher=False), "school")
        )
        return counted.order_by(*self.get_ordering(request))

    def get_search_results(self, request, queryset, search_term):
        return super().get_search_results(request, queryset, school_search_text(search_term) or search_term)

    def has_delete_permission(self, request, obj=None):
        return False  # Untick "shown to students" instead, so that no student loses their school.

    @admin.display(description="our students", ordering="student_count")
    def students(self, school):
        if not school.student_count:
            return 0
        address = reverse("admin:content_studentrecord_changelist")
        return format_html('<a href="{}?school__id__exact={}">{}</a>', address, school.pk, school.student_count)


@admin.register(StudentRecord)
class StudentRecordAdmin(RegisterAdmin):
    list_display = (
        "number",
        "first_name",
        "last_name",
        "email",
        "cell",
        "is_adult",
        "curriculum",
        "academic_level",
        "registered",
        "courses",
        "live_classes",
        "number_emailed",
        "is_active",
    )
    list_display_links = ("number", "first_name")
    list_filter = ("is_active", "created_at", "curriculum", "academic_level", SchoolProvinceFilter)
    list_editable = ("is_active",)
    ordering = ("-created_at", "-pk")
    search_fields = (
        "student_number",
        "email",
        "first_name",
        "last_name",
        "mobile",
        "institution",
        "supabase_user_id",
    )
    readonly_fields = ("student_number", "supabase_user_id", "email", "created_at", "updated_at")
    autocomplete_fields = ("school",)
    lists_teachers = False
    inlines = (PastGradeInline, EnrollmentInline, PaymentInline)
    export_columns = (
        ("Student number", "student_number"),
        ("First name", "first_name"),
        ("Last name", "last_name"),
        ("Email", "email"),
        ("Cell number", "mobile"),
        ("18 or older", "adult_word"),
        ("School", "institution"),
        ("School province", "school_province"),
        ("School EMIS number", "school_code"),
        ("Curriculum", "curriculum_name"),
        ("Grade or level", "academic_level"),
        ("Registered", "created_at"),
        ("Courses", "courses"),
        ("Live classes", "live_classes"),
        ("Active", "active_word"),
    )

    def get_queryset(self, request):
        enrolled = Enrollment.objects.filter(status__in=(Enrollment.Status.ACTIVE, Enrollment.Status.COMPLETED))
        people = super().get_queryset(request)
        # Learners and teachers have a register each. Boxes that pick a student, and links to one record, find both.
        name = f"content_{self.model._meta.model_name}_"
        if request.resolver_match and request.resolver_match.url_name in (f"{name}changelist", f"{name}export"):
            people = people.filter(is_teacher=self.lists_teachers)
        return people.select_related("school").annotate(
            course_count=_count(enrolled, "student"),
            class_count=_count(_classes(), "student"),
            emailed_at=_emailed_at("student"),
        )

    @admin.display(description="student number", ordering="student_number")
    def number(self, student):
        return _one_line(student.student_number)

    @admin.display(description="cell number", ordering="mobile")
    def cell(self, student):
        return _one_line(student.mobile)

    @admin.display(description="registered", ordering="created_at")
    def registered(self, student):
        return _day(student.created_at)

    @admin.display(description="courses", ordering="course_count")
    def courses(self, student):
        return student.course_count

    def lookup_allowed(self, lookup, value, request=None):
        return lookup == "school__id__exact" or super().lookup_allowed(lookup, value, request)

    def save_model(self, request, student, form, change):
        """A grade that staff change starts a fresh school year, and the old one is kept for paid courses."""
        before = form.initial.get("curriculum"), form.initial.get("academic_level")
        moved = change and {"curriculum", "academic_level"} & set(form.changed_data)
        if moved and "grade_year" not in form.changed_data:
            student.grade_year = school_year()
        if "school" in form.changed_data and student.school and "institution" not in form.changed_data:
            student.institution = student.school.name
        super().save_model(request, student, form, change)
        if moved and valid_scope(*before):
            student.past_grades.create(
                curriculum=before[0], academic_level=before[1], school_year=form.initial.get("grade_year")
            )

    def school_province(self, student):
        return student.school.province if student.school else ""

    def school_code(self, student):
        return student.school.code if student.school else ""

    def curriculum_name(self, student):
        return student.get_curriculum_display()

    def adult_word(self, student):
        return {True: "Yes", False: "No"}.get(student.is_adult, "")

    def active_word(self, student):
        return "Yes" if student.is_active else "No"


@admin.register(SchoolTeacher)
class SchoolTeacherAdmin(StudentRecordAdmin):
    """School teachers in training, with the school, subjects and grades that each one teaches."""

    lists_teachers = True
    list_display = (
        *StudentRecordAdmin.list_display[:5],
        "institution",
        "teaching_subjects",
        "teaching_grades",
        *StudentRecordAdmin.list_display[8:],
    )
    list_filter = ("is_active", "created_at", SchoolProvinceFilter)
    search_fields = (*StudentRecordAdmin.search_fields, "teaching_subjects", "teaching_grades")
    export_columns = (
        ("Teacher number", "student_number"),
        *(column for column in StudentRecordAdmin.export_columns[1:] if column[1] != "adult_word"),
        ("Teaches subjects", "teaching_subjects"),
        ("Teaches grades", "teaching_grades"),
    )

    @admin.display(description="teacher number", ordering="student_number")
    def number(self, teacher):
        return super().number(teacher)


class WorkingFilter(admin.SimpleListFilter):
    title = "employment"
    parameter_name = "working"

    def lookups(self, request, model_admin):
        return [("yes", "Working for us"), ("no", "Left")]

    def queryset(self, request, queryset):
        return queryset.filter(left_at__isnull=self.value() == "yes") if self.value() in {"yes", "no"} else queryset


@admin.register(TutorRecord)
class TutorRecordAdmin(RegisterAdmin):
    list_display = (
        "number",
        "name",
        "email",
        "status",
        "joined",
        "left",
        "live_classes",
        "number_emailed",
    )
    list_display_links = ("number", "name")
    list_filter = (WorkingFilter, "joined_at")
    ordering = ("-joined_at", "-pk")
    search_fields = ("tutor_number", "name", "email")
    fields = readonly_fields = (
        "tutor_number",
        "name",
        "email",
        "tutor",
        "status",
        "joined_at",
        "left_at",
        "live_classes",
        "number_emailed",
    )
    export_columns = (
        ("Tutor number", "tutor_number"),
        ("Name", "name"),
        ("Email", "email"),
        ("Status", "status"),
        ("Joined", "joined_at"),
        ("Left", "left_at"),
        ("Live classes", "live_classes"),
    )

    def has_delete_permission(self, request, obj=None):
        return False  # The register keeps everyone who ever worked here.

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(class_count=_count(_classes(), "slot__tutor", "tutor"), emailed_at=_emailed_at("tutor"))
        )

    @admin.display(description="tutor number", ordering="tutor_number")
    def number(self, record):
        return _one_line(record.tutor_number)

    @admin.display(description="joined", ordering="joined_at")
    def joined(self, record):
        return _day(record.joined_at)

    @admin.display(description="left", ordering="left_at")
    def left(self, record):
        return _day(record.left_at)

    @admin.display(description="status", ordering="left_at")
    def status(self, record):
        return "Left" if record.left_at else "Working for us"
