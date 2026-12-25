from django.contrib import admin

from .admin_invoices import ArchivedInvoiceAdminMixin
from .payment_models import Invoice, NotificationOutbox, PaymentWebhookEvent, ServiceTicket, StudentAlert
from .services.payment_alerts import payments_needing_attention, reason_in_words


class ImmutablePaymentArtifactAdmin(admin.ModelAdmin):
    list_per_page = 30

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class NeedsAttentionFilter(admin.SimpleListFilter):
    title = "needs attention"
    parameter_name = "attention"

    def lookups(self, request, model_admin):
        return [("yes", "Money may have been paid, but not matched to an order")]

    def queryset(self, request, queryset):
        return payments_needing_attention(queryset) if self.value() == "yes" else queryset


@admin.register(PaymentWebhookEvent)
class PaymentWebhookEventAdmin(ImmutablePaymentArtifactAdmin):
    list_display = (
        "provider_reference",
        "payment_status",
        "local_reference",
        "state",
        "problem",
        "attempts",
        "verified_at",
        "processed_at",
    )
    list_filter = (NeedsAttentionFilter, "provider", "payment_status", "state", "created_at")
    search_fields = ("provider_reference", "local_reference", "payment__reference")
    readonly_fields = (
        "provider",
        "provider_reference",
        "payment_status",
        "local_reference",
        "payment",
        "payload_hash",
        "state",
        "attempts",
        "problem",
        "last_error_code",
        "verified_at",
        "processed_at",
        "alerted_at",
        "created_at",
        "updated_at",
    )

    @admin.display(description="Problem")
    def problem(self, obj):
        return reason_in_words(obj.last_error_code) if obj.last_error_code else "None"


@admin.register(Invoice)
class InvoiceAdmin(ArchivedInvoiceAdminMixin, ImmutablePaymentArtifactAdmin):
    list_display = (
        "invoice_number",
        "student",
        "course",
        "amount",
        "currency",
        "issued_at",
        "pdf_generated_at",
    )
    list_filter = ("issued_at", "pdf_generated_at")
    search_fields = ("invoice_number", "payment__reference", "student__email", "course__title")
    readonly_fields = (
        "payment",
        "invoice_number",
        "archived_invoice",
        "student",
        "course",
        "amount",
        "currency",
        "issued_at",
        "pdf_storage_path",
        "pdf_sha256",
        "pdf_generated_at",
        "pdf_last_error_code",
        "created_at",
        "updated_at",
    )


@admin.register(ServiceTicket)
class ServiceTicketAdmin(ImmutablePaymentArtifactAdmin):
    list_display = ("ticket_number", "payment", "enrollment", "status", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("ticket_number", "payment__reference", "enrollment__student__email")
    readonly_fields = ("payment", "enrollment", "ticket_number", "status", "created_at", "updated_at")


@admin.register(NotificationOutbox)
class NotificationOutboxAdmin(ImmutablePaymentArtifactAdmin):
    list_display = ("event_type", "payment", "destination", "status", "accepted_at", "created_at")
    list_filter = ("status", "event_type", "created_at")
    search_fields = ("payment__reference", "destination")
    readonly_fields = (
        "payment",
        "event_type",
        "destination",
        "status",
        "accepted_at",
        "payload",
        "created_at",
        "updated_at",
    )

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        if not request.user.is_superuser:
            return [field for field in fields if field != "payload"]
        return fields

    @admin.display(description="Accepted by email backend at")
    def accepted_at(self, obj):
        if obj and obj.status == NotificationOutbox.Status.SENT:
            return obj.updated_at
        return None


@admin.register(StudentAlert)
class StudentAlertAdmin(ImmutablePaymentArtifactAdmin):
    list_display = ("title", "recipient", "category", "sent_at", "attempts", "last_error", "created_at")
    list_filter = ("category", ("sent_at", admin.EmptyFieldListFilter), "title", "created_at")
    search_fields = ("key", "recipient", "title", "message")
    readonly_fields = (
        "student",
        "recipient",
        "category",
        "title",
        "message",
        "details",
        "href",
        "sent_at",
        "attempts",
        "last_error",
        "created_at",
    )
