from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from .billing import record_manual
from .forms import ManualSettlementForm
from .models import (
    GradeLevel,
    LearnerEnrollment,
    NotificationLog,
    Pricing,
    School,
    SchoolInvoice,
    SchoolMember,
    UploadJob,
)
from .tasks import notify_learner_upload
from .uploads import upload_storage


def _mfa(request):
    return (
        settings.SCHOOLS_PORTAL_ENABLED
        and settings.SCHOOLS_DEPLOYMENT_ENV == "staging"
        and request.user.is_active
        and request.user.is_staff
        and bool(getattr(request.user, "is_verified", lambda: False)())
    )


class SchoolStaffAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return _mfa(request) and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return _mfa(request) and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return _mfa(request) and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return _mfa(request) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(School)
class SchoolAdmin(SchoolStaffAdmin):
    list_display = (
        "name",
        "emis",
        "province",
        "school_type",
        "approved_at",
        "learner_count",
        "payment_status",
        "upload",
    )
    list_filter = ("province", "school_type")
    search_fields = ("name", "emis")
    readonly_fields = ("approved_at",)
    actions = ("approve_school",)

    def get_queryset(self, request):
        from django.db.models import Count, Exists, OuterRef

        return (
            super()
            .get_queryset(request)
            .annotate(
                _learner_count=Count("enrollments"),
                _paid=Exists(
                    SchoolInvoice.objects.filter(
                        school_id=OuterRef("pk"), coverage_until__gt=timezone.now(), paid_at__isnull=False
                    )
                ),
            )
        )

    @admin.display(description="Learners")
    def learner_count(self, school):
        return school._learner_count

    @admin.display(description="Current invoice paid", boolean=True)
    def payment_status(self, school):
        return school._paid

    @admin.display(description="Upload on behalf")
    def upload(self, school):
        return format_html('<a href="{}">Upload learners</a>', reverse("school_portal:dashboard", args=[school.pk]))

    @admin.action(
        description="Approve selected schools after verifying EMIS and school authority", permissions=["change"]
    )
    def approve_school(self, request, queryset):
        ready = queryset.filter(members__verified_at__isnull=False, members__active=True, approved_at__isnull=True)
        count = ready.update(approved_at=timezone.now())
        self.message_user(request, f"{count} verified school(s) approved.")


@admin.register(UploadJob)
class UploadJobAdmin(SchoolStaffAdmin):
    list_display = ("id", "school", "status", "total_rows", "created_count", "rejected_count", "created_at", "original")
    list_filter = ("status", "school__province", "school__school_type")
    search_fields = ("school__name", "school__emis", "id")
    actions = ("retry_notifications",)
    readonly_fields = tuple(field.name for field in UploadJob._meta.fields)

    def has_add_permission(self, request):
        return False

    def get_urls(self):
        return [
            path(
                "<uuid:job_id>/original/",
                self.admin_site.admin_view(self.download),
                name="school_portal_upload_original",
            ),
            *super().get_urls(),
        ]

    @admin.display(description="Original")
    def original(self, job):
        if job.original_key:
            return format_html(
                '<a href="{}">Download original</a>', reverse("admin:school_portal_upload_original", args=[job.pk])
            )
        return "Not stored"

    def download(self, request, job_id):
        job = get_object_or_404(UploadJob.objects.select_related("school"), pk=job_id)
        if not self.has_view_permission(request, job):
            raise PermissionDenied
        if not job.original_key.startswith(f"school-uploads/schools/{job.school.emis}/{job.pk}/original."):
            raise Http404
        response = redirect(upload_storage().url(job.original_key, expire=300))
        response["Cache-Control"] = "private, no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response

    @admin.action(permissions=["change"], description="Retry confirmed failed upload notifications")
    def retry_notifications(self, request, queryset):
        for job_id in queryset.values_list("pk", flat=True)[:100]:
            notify_learner_upload.delay(str(job_id), only_failed=True)
        self.message_user(request, "Confirmed failures queued for a retry check.")


@admin.register(SchoolInvoice)
class SchoolInvoiceAdmin(SchoolStaffAdmin):
    list_display = ("id", "school", "learner_count", "total", "paid_at", "coverage_until", "record_link")
    list_filter = ("school__province", "school__school_type")
    readonly_fields = tuple(field.name for field in SchoolInvoice._meta.fields)

    def has_add_permission(self, request):
        return False

    def get_urls(self):
        return [
            path(
                "<uuid:invoice_id>/settle/",
                self.admin_site.admin_view(self.settle),
                name="school_portal_invoice_settle",
            ),
            *super().get_urls(),
        ]

    @admin.display(description="Manual payment")
    def record_link(self, invoice):
        if not invoice.paid_at:
            return format_html(
                '<a href="{}">Record EFT or PO</a>', reverse("admin:school_portal_invoice_settle", args=[invoice.pk])
            )
        return "Paid"

    def settle(self, request, invoice_id):
        if not _mfa(request) or not request.user.has_perm("school_portal.add_settlement"):
            raise PermissionDenied
        invoice = get_object_or_404(SchoolInvoice, pk=invoice_id)
        form = ManualSettlementForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            values = form.cleaned_data
            try:
                record_manual(
                    invoice_id=invoice.pk,
                    actor=request.user,
                    reference=values["external_reference"],
                    amount=values["amount"],
                    method=values["method"],
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                self.message_user(request, "Payment recorded.", messages.SUCCESS)
                return redirect("admin:school_portal_schoolinvoice_change", invoice.pk)
        return render(request, "school_portal/page.html", {"title": "Record verified school payment", "form": form})


@admin.register(LearnerEnrollment, NotificationLog, SchoolMember)
class RestrictedDataAdmin(SchoolStaffAdmin):
    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


admin.site.register((GradeLevel, Pricing), SchoolStaffAdmin)
