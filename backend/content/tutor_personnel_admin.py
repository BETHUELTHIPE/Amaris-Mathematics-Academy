from io import BytesIO

from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from .services.tutor_personnel import digest
from .tutor_personnel_models import TutorPersonnelRecord as Record


class ContractIssueForm(forms.ModelForm):
    class Meta:
        model = Record
        fields = ("tutor", "body")

    def clean_tutor(self):
        tutor = self.cleaned_data["tutor"]
        if not tutor.is_active or not tutor.email or not tutor.groups.filter(name="Tutors").exists():
            raise forms.ValidationError("Choose an active approved tutor with an email address.")
        return tutor

    def clean_body(self):
        text = self.cleaned_data["body"].strip()
        if not 20 <= len(text) <= 12000:
            raise forms.ValidationError("Supply the complete, reviewed employment agreement text.")
        return text


@admin.register(Record)
class TutorPersonnelAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tutor",
        "kind",
        "status",
        "submitted_at",
        "primary_at",
        "backup_at",
        "emailed_at",
        "download_pdf_link",
    )
    list_filter = ("kind", "status")
    actions = ("approve_requests", "decline_requests")

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_fields(self, request, obj=None):
        if obj is None:
            return ("tutor", "body")
        return (
            "id",
            "tutor",
            "kind",
            "status",
            "body",
            "start_date",
            "end_date",
            "signed_name",
            "tutor_email",
            "issued_by",
            "created_at",
            "submitted_at",
            "reviewed_by",
            "reviewed_at",
            "primary_at",
            "backup_at",
            "emailed_at",
            "attempts",
            "retry_at",
            "download_pdf_link",
        )

    def get_readonly_fields(self, request, obj=None):
        return self.get_fields(request, obj) if obj else ()

    @admin.display(description="Signed PDF")
    def download_pdf_link(self, obj):
        if not obj.submitted_at or not obj.sha256:
            return "Not submitted"
        url = reverse("admin:content_tutorpersonnelrecord_pdf", args=(obj.pk,))
        return format_html('<a href="{}">Download PDF</a>', url)

    def get_urls(self):
        return [
            path(
                "<uuid:object_id>/signed-pdf/",
                self.admin_site.admin_view(self.download_pdf),
                name="content_tutorpersonnelrecord_pdf",
            ),
        ] + super().get_urls()

    def download_pdf(self, request, object_id):
        if not self.has_module_permission(request):
            raise PermissionDenied
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        row = get_object_or_404(
            Record.objects.only("id", "pdf", "sha256", "submitted_at"), pk=object_id, submitted_at__isnull=False
        )
        data = bytes(row.pdf or b"")
        if not data.startswith(b"%PDF-") or digest(data) != row.sha256:
            return HttpResponse("The document could not be verified.", status=503, content_type="text/plain")
        response = FileResponse(
            BytesIO(data), as_attachment=True, filename=f"{row}.pdf", content_type="application/pdf"
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = ContractIssueForm
        return super().get_form(request, obj, **kwargs)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.kind = Record.Kind.CONTRACT
            obj.status = Record.Status.OFFERED
            obj.issued_by = request.user
            super().save_model(request, obj, form, change)

    @admin.action(description="Approve / acknowledge selected submitted requests")
    def approve_requests(self, request, queryset):
        if self.has_module_permission(request):
            queryset.filter(
                status=Record.Status.SUBMITTED, kind__in=(Record.Kind.LEAVE, Record.Kind.RESIGNATION)
            ).update(status=Record.Status.APPROVED, reviewed_at=timezone.now(), reviewed_by=request.user)

    @admin.action(description="Decline selected submitted requests")
    def decline_requests(self, request, queryset):
        if self.has_module_permission(request):
            queryset.filter(
                status=Record.Status.SUBMITTED, kind__in=(Record.Kind.LEAVE, Record.Kind.RESIGNATION)
            ).update(status=Record.Status.DECLINED, reviewed_at=timezone.now(), reviewed_by=request.user)
