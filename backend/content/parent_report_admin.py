"""Parents, and the progress reports they were sent."""

from datetime import timedelta

from django.contrib import admin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from .admin import TimeStampedAdmin
from .models import StudentRecord
from .parent_report_models import ParentContact, ProgressReport
from .services.parent_contacts import staff_changed_address
from .services.progress_reports import PERIOD, period_text, report_figures, report_filename, report_pdf, summary


def _pdf(report):
    response = HttpResponse(report_pdf(report), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{report_filename(report)}"'
    response["Cache-Control"] = "private, no-store"
    return response


@admin.register(ParentContact)
class ParentContactAdmin(TimeStampedAdmin):
    list_display = ("name", "email", "student", "status", "asked_at", "confirmed_at", "example")
    list_filter = ("status",)
    list_select_related = ("student",)
    search_fields = ("name", "email", "student__first_name", "student__last_name", "student__student_number")
    autocomplete_fields = ("student",)
    fields = ("student", "name", "email", "status", "asked_at", "times_asked", "confirmed_at", "stopped_at")
    readonly_fields = ("status", "asked_at", "times_asked", "confirmed_at", "stopped_at")

    def get_readonly_fields(self, request, obj=None):
        return (*self.readonly_fields, "student") if obj else self.readonly_fields

    def save_model(self, request, obj, form, change):
        # Only the parent can agree, so a new address always starts as waiting.
        if change and "email" in form.changed_data:
            staff_changed_address(obj)
        super().save_model(request, obj, form, change)

    def get_urls(self):
        return [
            path(
                "<int:object_id>/example/",
                self.admin_site.admin_view(self.example_view),
                name="content_parentcontact_example",
            ),
            *super().get_urls(),
        ]

    @admin.display(description="last 14 days")
    def example(self, contact):
        url = reverse("admin:content_parentcontact_example", args=[contact.pk])
        return format_html('<a href="{}" target="_blank" rel="noopener">See report</a>', url)

    def example_view(self, request, object_id):
        """The report as it would be for the 14 days up to today. It is not saved or sent."""
        contact = get_object_or_404(self.get_queryset(request), pk=object_id)
        if not self.has_view_permission(request, contact):
            return HttpResponse(status=403)
        first_day = timezone.localdate() - PERIOD + timedelta(days=1)
        student: StudentRecord = contact.student
        return _pdf(ProgressReport(student=student, period_start=first_day, figures=report_figures(student, first_day)))


@admin.register(ProgressReport)
class ProgressReportAdmin(TimeStampedAdmin):
    """Every report, exactly as the parent received it."""

    list_display = ("student", "period", "emailed_to", "emailed_at", "last_error", "pdf_link")
    list_filter = ("period_start", ("emailed_at", admin.EmptyFieldListFilter))
    list_select_related = ("student",)
    search_fields = ("student__first_name", "student__last_name", "student__student_number", "emailed_to")
    fields = readonly_fields = (
        "reference",
        "student",
        "period",
        "report_summary",
        "emailed_to",
        "emailed_at",
        "last_error",
        "pdf_link",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def get_urls(self):
        return [
            path("<int:object_id>/pdf/", self.admin_site.admin_view(self.pdf_view), name="content_progressreport_pdf"),
            *super().get_urls(),
        ]

    @admin.display(description="two weeks", ordering="period_start")
    def period(self, report):
        return period_text(report.figures)

    @admin.display(description="summary")
    def report_summary(self, report):
        return ", ".join(f"{label}: {value}" for label, value in summary(report.figures))

    @admin.display(description="report")
    def pdf_link(self, report):
        url = reverse("admin:content_progressreport_pdf", args=[report.pk])
        return format_html('<a href="{}" target="_blank" rel="noopener">Open PDF</a>', url)

    def pdf_view(self, request, object_id):
        report = get_object_or_404(self.get_queryset(request).select_related("student"), pk=object_id)
        if not self.has_view_permission(request, report):
            return HttpResponse(status=403)
        return _pdf(report)
