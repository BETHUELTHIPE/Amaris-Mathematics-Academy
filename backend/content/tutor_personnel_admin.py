from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html
from .services.homework_storage import digest
from django.utils import timezone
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
    list_display = ("id", "tutor", "kind", "status", "submitted_at", "primary_at", "backup_at", "emailed_at")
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

    def get_urls(self):
        return [
            path(
                "<uuid:record_id>/signed-pdf/",
                self.admin_site.admin_view(self.signed_pdf),
                name="content_tutorpersonnelrecord_signed_pdf",
            )
        ] + super().get_urls()

    def signed_pdf(self, request, record_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        record = get_object_or_404(
            Record.objects.only("id", "kind", "status", "pdf", "sha256"),
            pk=record_id, kind=Record.Kind.CONTRACT, status=Record.Status.ACCEPTED,
        )
        data = bytes(record.pdf or b"")
        if not data or digest(data) != record.sha256:
            return HttpResponse("Signed PDF temporarily unavailable.", status=503)
        response = FileResponse(
            ContentFile(data), as_attachment=True, filename=f"{record}.pdf",
            content_type="application/pdf",
        )
        response["Cache-Control"] = "private, no-store"
        return response

    @admin.display(description="Signed PDF")
    def signed_pdf_link(self, obj):
        if obj.kind != Record.Kind.CONTRACT or obj.status != Record.Status.ACCEPTED:
            return "Not yet accepted"
        url = reverse("admin:content_tutorpersonnelrecord_signed_pdf", args=(obj.pk,))
        return format_html('<a href="{}">Download signed PDF</a>', url)

    def get_fields(self, request, obj=None):
        if obj is None:
            return ("tutor", "body")
        return ("id", "tutor", "kind", "status", "body", "start_date", "end_date", "signed_name", "tutor_email", "issued_by", "created_at", "submitted_at", "reviewed_by", "reviewed_at", "primary_at", "backup_at", "emailed_at", "attempts", "retry_at", "signed_pdf_link")

    def get_readonly_fields(self, request, obj=None):
        return self.get_fields(request, obj) if obj else ()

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
            queryset.filter(status=Record.Status.SUBMITTED, kind__in=(Record.Kind.LEAVE, Record.Kind.RESIGNATION)).update(status=Record.Status.APPROVED, reviewed_at=timezone.now(), reviewed_by=request.user)

    @admin.action(description="Decline selected submitted requests")
    def decline_requests(self, request, queryset):
        if self.has_module_permission(request):
            queryset.filter(status=Record.Status.SUBMITTED, kind__in=(Record.Kind.LEAVE, Record.Kind.RESIGNATION)).update(status=Record.Status.DECLINED, reviewed_at=timezone.now(), reviewed_by=request.user)
