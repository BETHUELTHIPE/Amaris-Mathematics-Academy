from collections import Counter

from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models import F, OuterRef, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from .activity import record_download
from .billing import record_manual
from .forms import DirectorySelectionForm, InstitutionReviewForm, ManualSettlementForm
from .institutions import verify_primary
from .models import (
    ActivityEvent,
    DirectoryEntry,
    GradeLevel,
    Institution,
    LearnerEnrollment,
    LearnerSetupAdminNotice,
    LearnerSetupInvite,
    NotificationLog,
    Pricing,
    SchoolArtifactDownload,
    SchoolCourseGrant,
    SchoolInvoice,
    SchoolMember,
    SectorPricing,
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


@admin.register(Institution)
class SchoolAdmin(SchoolStaffAdmin):
    list_display = (
        "name",
        "identifier",
        "province",
        "sector",
        "exam_body",
        "needs_exam_review",
        "approved_at",
        "learner_count",
        "payment_status",
        "upload",
        "claim_review",
    )
    list_filter = ("province", "sector", "exam_body", "needs_exam_review")
    search_fields = ("name", "identifier", "reported_identifier")
    readonly_fields = (
        "approved_at",
        "exam_body_verified_at",
        "exam_body",
        "sector",
        "identifier",
        "directory_entry",
        "reported_identifier",
        "primary_claimant",
        "needs_exam_review",
    )
    change_list_template = "school_portal/institution_changelist.html"

    def has_add_permission(self, request):
        return False

    def get_urls(self):
        return [
            path(
                "find-for-upload/",
                self.admin_site.admin_view(self.find_for_upload),
                name="school_portal_institution_upload_search",
            ),
            path(
                "<uuid:institution_id>/verify-claim/",
                self.admin_site.admin_view(self.review),
                name="school_portal_institution_claim",
            ),
            *super().get_urls(),
        ]

    def find_for_upload(self, request):
        if not _mfa(request) or not request.user.has_perm("school_portal.add_uploadjob"):
            raise PermissionDenied
        form = DirectorySelectionForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            institution = get_object_or_404(
                Institution,
                directory_entry=form.cleaned_data["directory_entry"],
                approved_at__isnull=False,
                exam_body_verified_at__isnull=False,
            )
            return redirect("school_portal:dashboard", institution.pk)
        return render(request, "school_portal/institution_admin_search.html", {"form": form})

    def review(self, request, institution_id):
        institution = get_object_or_404(Institution, pk=institution_id)
        if not self.has_change_permission(request, institution):
            raise PermissionDenied
        form = InstitutionReviewForm(
            request.POST or None, institution=institution, initial={"exam_body": institution.exam_body}
        )
        if request.method == "POST" and form.is_valid():
            try:
                verify_primary(
                    institution.pk,
                    member_id=form.cleaned_data["member"].pk,
                    exam_body=form.cleaned_data["exam_body"],
                    directory_entry=form.cleaned_data["directory_entry"],
                    official_identifier=form.cleaned_data["official_identifier"],
                    official_evidence=form.cleaned_data["official_evidence"],
                    campus_parent=form.cleaned_data["campus_parent"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            except IntegrityError:
                form.add_error(None, "This identifier is already under a verified or concurrent review.")
            else:
                return redirect("admin:school_portal_institution_change", institution.pk)
        return render(
            request,
            "school_portal/institution_review.html",
            {
                "form": form,
                "offer_directory_picker": not institution.directory_entry_id,
                "entry": institution.directory_entry,
                "reported_identifier": institution.reported_identifier,
            },
        )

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

    @admin.display(description="Claim review")
    def claim_review(self, institution):
        return format_html(
            '<a href="{}">Verify claim</a>', reverse("admin:school_portal_institution_claim", args=[institution.pk])
        )


@admin.register(UploadJob)
class UploadJobAdmin(SchoolStaffAdmin):
    list_display = ("id", "school", "status", "total_rows", "created_count", "rejected_count", "created_at", "original")
    list_filter = ("status", "school__province", "school__sector", "school__exam_body")
    search_fields = ("school__name", "school__identifier", "id")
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
        if not job.original_key.startswith(f"school-uploads/schools/{job.school.identifier}/{job.pk}/original."):
            raise Http404
        signed_url = upload_storage().url(job.original_key, expire=300)
        record_download(
            user=request.user, kind=SchoolArtifactDownload.Kind.UPLOAD, object_ref=job.pk, storage_key=job.original_key
        )
        response = redirect(signed_url)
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
    list_filter = ("school__province", "school__exam_body")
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


@admin.register(NotificationLog, SchoolMember)
class RestrictedDataAdmin(SchoolStaffAdmin):
    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(LearnerEnrollment)
class LearnerEnrollmentAdmin(RestrictedDataAdmin):
    list_display = ("first_name", "last_name", "school", "setup_mail_status", "setup_link_used")
    list_select_related = ("school",)
    search_fields = ("first_name", "last_name", "school__name")

    def get_queryset(self, request):
        relevant = LearnerSetupInvite.objects.filter(learner_id=OuterRef("pk")).order_by(
            F("consumed_at").desc(nulls_last=True), "-created_at", "-pk"
        )
        return (
            super()
            .get_queryset(request)
            .annotate(
                setup_invite_pk=Subquery(relevant.values("pk")[:1]),
                setup_delivery=Subquery(relevant.values("delivery")[:1]),
                setup_smtp_at=Subquery(relevant.values("smtp_accepted_at")[:1]),
                setup_used_at=Subquery(relevant.values("consumed_at")[:1]),
            )
        )

    def get_readonly_fields(self, request, obj=None):
        return (
            *super().get_readonly_fields(request, obj),
            "setup_mail_status",
            "setup_mail_accepted",
            "setup_link_used",
            "setup_admin_alerts",
        )

    @admin.display(description="Setup email status")
    def setup_mail_status(self, obj):
        return {
            LearnerSetupInvite.Delivery.SENT: "Accepted by mail server; inbox placement not verified",
            LearnerSetupInvite.Delivery.PREPARING: "Sending or outcome uncertain",
            LearnerSetupInvite.Delivery.FAILED: "Not sent",
        }.get(obj.setup_delivery, "No setup email")

    @admin.display(description="Mail server accepted at")
    def setup_mail_accepted(self, obj):
        return obj.setup_smtp_at

    @admin.display(description="Setup link successfully used at", ordering="setup_used_at")
    def setup_link_used(self, obj):
        return obj.setup_used_at

    @admin.display(description="Admin setup alerts")
    def setup_admin_alerts(self, obj):
        if not obj.setup_used_at:
            return "Not triggered; setup is not complete."
        counts = Counter(
            LearnerSetupAdminNotice.objects.filter(invite_id=obj.setup_invite_pk).values_list("status", flat=True)
        )
        if not counts:
            return "Not queued; no configured recipients or alerts were disabled."
        return "; ".join(
            f"{label}: {counts[code]}" for code, label in LearnerSetupAdminNotice.Status.choices if counts[code]
        )


admin.site.register((GradeLevel, Pricing, SectorPricing), SchoolStaffAdmin)


@admin.register(ActivityEvent)
class SchoolActivityAdmin(RestrictedDataAdmin):
    list_display = ("occurred_at", "role", "event_type", "user_id", "object_type", "object_ref")
    list_filter = ("role", "event_type", "occurred_at")
    search_fields = ("object_ref",)

    def get_readonly_fields(self, request, obj=None):
        return (
            "user_id",
            "learner_id",
            "role",
            "event_type",
            "object_type",
            "object_ref",
            "occurred_at",
            "duration_seconds",
            "score",
            "result",
            "students_affected",
        )

    fields = (
        "user_id",
        "learner_id",
        "role",
        "event_type",
        "object_type",
        "object_ref",
        "occurred_at",
        "duration_seconds",
        "score",
        "result",
        "students_affected",
    )


@admin.register(SchoolArtifactDownload)
class SchoolArtifactDownloadAdmin(RestrictedDataAdmin):
    list_display = ("kind", "object_ref", "actor_id", "issued_at")
    list_filter = ("kind", "issued_at")

    def get_readonly_fields(self, request, obj=None):
        return ("actor_id", "kind", "object_ref", "storage_key", "issued_at")

    fields = ("actor_id", "kind", "object_ref", "storage_key", "issued_at")


@admin.register(DirectoryEntry)
class InstitutionDirectoryAdmin(SchoolStaffAdmin):
    list_display = ("name", "town", "province", "sector", "exam_body", "source_period", "claimable", "present")
    list_filter = ("source", "province", "sector", "kind", "exam_body", "present")
    search_fields = ("name", "town", "official_identifier")
    readonly_fields = tuple(field.name for field in DirectoryEntry._meta.fields)

    def has_add_permission(self, request):
        return False


from . import reports_admin  # noqa: E402,F401


@admin.register(SchoolCourseGrant)
class SchoolCourseGrantAdmin(SchoolStaffAdmin):
    list_display = ("course", "enabled", "updated_at")
    raw_id_fields = ("course",)
    list_filter = ("enabled",)
    search_fields = ("course__title", "course__slug")

    def has_module_permission(self, request):
        return request.user.is_superuser and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return request.user.is_superuser and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_change_permission(request, obj)

from . import tutor_ops_admin  # noqa: E402,F401

from . import student_ops_admin  # noqa: E402,F401
