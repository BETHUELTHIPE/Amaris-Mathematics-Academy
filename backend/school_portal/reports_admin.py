"""Read-only report desk and audited five-minute downloads."""

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.html import format_html_join

from .activity import record_download
from .report_tasks import generate_weekly_activity_report
from .report_workbooks import FILENAMES, LOCAL, complete_artifact_set, weekly_period
from .reports_models import ReportNotificationLog, ReportRun, TutorReportContact
from .weekly_reports import ReportUnavailable, report_storage, signed_report_download


def _authorized(request):
    user = request.user
    return (
        user.is_active and user.is_staff and user.is_superuser and bool(getattr(user, "is_verified", lambda: False)())
    )


class _Restricted(admin.ModelAdmin):
    def has_view_permission(self, request, obj=None):
        return _authorized(request)

    def has_module_permission(self, request):
        return _authorized(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RunForm(forms.Form):
    friday = forms.DateField(
        label="Week ending Friday (South African date)", widget=forms.DateInput(attrs={"type": "date"})
    )
    confirm = forms.BooleanField(label="Run the report and send the Friday emails if report email is enabled.")

    def clean_friday(self):
        day = self.cleaned_data["friday"]
        try:
            weekly_period(timezone.now(), friday=day)
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from None
        return day


@admin.register(ReportRun)
class ReportRunAdmin(_Restricted):
    list_display = ("period_start", "period_end", "status", "attempts", "row_counts")
    list_filter = ("status", "report_type", "period_start")
    readonly_fields = (
        "report_type",
        "period_start",
        "period_end",
        "status",
        "attempts",
        "row_counts",
        "started_at",
        "finished_at",
        "next_retry_at",
        "failure_code",
        "downloads",
    )
    fields = readonly_fields
    change_list_template = "school_portal/weekly_report_changelist.html"

    def get_urls(self):
        return [
            path("run/", self.admin_site.admin_view(self.run_now), name="school_portal_reportrun_run"),
            path(
                "<uuid:pk>/download/<slug:kind>/",
                self.admin_site.admin_view(self.download),
                name="school_portal_reportrun_download",
            ),
            *super().get_urls(),
        ]

    @admin.display(description="Activity rows")
    def row_counts(self, obj):
        return f"Students: {obj.counts.get('STUDENT', 0)} · Tutors: {obj.counts.get('TUTOR', 0)}"

    @admin.display(description="Private reports")
    def downloads(self, obj):
        if obj.status != ReportRun.Status.SUCCEEDED or not complete_artifact_set(obj.artifacts):
            return "Available after the complete report succeeds."
        return format_html_join(
            " · ",
            '<a href="{}">Download {}</a>',
            (
                (reverse("admin:school_portal_reportrun_download", args=[obj.pk, kind]), name)
                for kind, name in FILENAMES.items()
                if kind in obj.artifacts
            ),
        )

    def download(self, request, pk, kind):
        if not _authorized(request):
            raise PermissionDenied
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        run = self.get_object(request, pk)
        if run is None:
            raise Http404
        try:
            key, url = signed_report_download(run, kind)
        except ReportUnavailable:
            raise Http404 from None
        # Fail closed if the append-only download audit cannot be persisted.
        record_download(user=request.user, kind="REPORT", object_ref=run.pk, storage_key=key)
        response = HttpResponseRedirect(url)
        add_never_cache_headers(response)
        response["Referrer-Policy"] = "no-referrer"
        return response

    def run_now(self, request):
        if not _authorized(request):
            raise PermissionDenied
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        day = weekly_period(timezone.now())[1].astimezone(LOCAL).date()
        form = RunForm(request.POST if request.method == "POST" else None, initial={"friday": day})
        if request.method == "POST" and form.is_valid():
            try:
                report_storage(allow_synthetic_sink=True)
                generate_weekly_activity_report.apply_async(args=[form.cleaned_data["friday"].isoformat()], retry=False)
            except Exception:
                form.add_error(None, "Could not queue this report. Verify staging storage and worker configuration.")
            else:
                self.message_user(request, "Weekly report requested.", messages.SUCCESS)
                return redirect("admin:school_portal_reportrun_changelist")
        return render(
            request,
            "school_portal/weekly_report_run.html",
            {
                **self.admin_site.each_context(request),
                "opts": self.model._meta,
                "form": form,
                "title": "Run weekly activity reports",
            },
        )


@admin.register(ReportNotificationLog)
class ReportNotificationLogAdmin(_Restricted):
    list_display = ("run", "audience", "status", "created_at", "accepted_at")
    list_filter = ("status", "audience")
    readonly_fields = ("run", "audience", "address", "status", "created_at", "accepted_at")
    fields = readonly_fields


@admin.register(TutorReportContact)
class TutorReportContactAdmin(admin.ModelAdmin):
    list_display = ("user", "cell")
    fields = ("user", "cell")

    def has_module_permission(self, request):
        return _authorized(request)

    def has_view_permission(self, request, obj=None):
        return _authorized(request)

    def has_add_permission(self, request):
        return _authorized(request)

    def has_change_permission(self, request, obj=None):
        return _authorized(request)

    def has_delete_permission(self, request, obj=None):
        return False
