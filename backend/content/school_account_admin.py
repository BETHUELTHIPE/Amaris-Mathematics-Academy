"""School accounts in the Amaris admin: check who asks, then approve, refuse or stop."""

from django.contrib import admin, messages
from django.utils.html import format_html_join

from .register_admin import _count, _day
from .school_account_models import SchoolAccount, SchoolLearner, SchoolStaff, SchoolTutor
from .services.school_accounts import SchoolAccountError, approve, refuse
from .services.school_tutors import grades_of, learners_per_tutor, tutors_by_grade, tutors_wanted


class SchoolStaffInline(admin.TabularInline):
    model = SchoolStaff
    extra = 0
    fields = readonly_fields = ("name", "email", "role", "levels", "created_at")
    verbose_name_plural = "people who can sign in for this school"

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(SchoolAccount)
class SchoolAccountAdmin(admin.ModelAdmin):
    list_display = ("school", "status", "applicant_name", "phone", "asked", "learners", "sharing", "people", "tutors")
    list_filter = ("status", "school__province", "created_at")
    search_fields = ("school__search_text", "school__code", "applicant_name", "applicant_email", "phone")
    list_select_related = ("school",)
    actions = ("approve_accounts", "refuse_accounts")
    inlines = (SchoolStaffInline,)
    fields = readonly_fields = (
        "status",
        "school",
        "province",
        "applicant_name",
        "applicant_position",
        "applicant_email",
        "phone",
        "asked",
        "decided_at",
        "learners",
        "sharing",
        "tutors",
        "tutors_of_each_grade",
    )

    def get_queryset(self, request):
        agreed = SchoolLearner.objects.filter(status=SchoolLearner.Status.AGREED)
        return (
            super()
            .get_queryset(request)
            .annotate(
                learner_count=_count(SchoolLearner.objects.all(), "account"),
                agreed_count=_count(agreed, "account"),
                staff_count=_count(SchoolStaff.objects.all(), "account"),
                tutor_count=_count(SchoolTutor.objects.all(), "account"),
            )
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False  # Stopping the account keeps the history and closes it at once.

    @admin.display(description="province", ordering="school__province")
    def province(self, account):
        return account.school.province

    @admin.display(description="asked on", ordering="created_at")
    def asked(self, account):
        return _day(account.created_at)

    @admin.display(description="learners", ordering="learner_count")
    def learners(self, account):
        return account.learner_count

    @admin.display(description="learners who share", ordering="agreed_count")
    def sharing(self, account):
        return account.agreed_count

    @admin.display(description="people", ordering="staff_count")
    def people(self, account):
        return account.staff_count

    @admin.display(description="tutor places", ordering="tutor_count")
    def tutors(self, account):
        return account.tutor_count

    @admin.display(description="tutors of each grade")
    def tutors_of_each_grade(self, account):
        learners, for_one = grades_of([account.pk])[account.pk], learners_per_tutor()
        rows = (
            (
                label,
                learners[grade],
                len(tutors),
                tutors_wanted(learners[grade], for_one),
                ", ".join(map(str, tutors)) or "No registered tutor has this grade yet.",
            )
            for grade, label, tutors in tutors_by_grade(account)
        )
        shown = format_html_join("", "<p><strong>{}, learners: {}. Tutors: {} of {}</strong><br>{}</p>", rows)
        return shown or "No learners yet"

    @admin.action(permissions=("change",), description="Approve: I checked that this person works at the school")
    def approve_accounts(self, request, queryset):
        for account in queryset:
            try:
                approve(account)
            except SchoolAccountError as exc:
                self.message_user(request, str(exc), messages.ERROR)
            else:
                self.message_user(request, f"{account} is open. We emailed {account.applicant_name}.", messages.SUCCESS)

    @admin.action(permissions=("change",), description="Refuse a request, or stop an open account")
    def refuse_accounts(self, request, queryset):
        for account in queryset:
            refuse(account)
        self.message_user(request, "Done. These schools can no longer see any learner.", messages.SUCCESS)
