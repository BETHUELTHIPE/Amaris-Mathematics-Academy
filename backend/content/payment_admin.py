from django.contrib import admin

from .admin_invoices import ArchivedInvoiceAdminMixin
from .payment_models import Invoice, NotificationOutbox, PaymentWebhookEvent, ServiceTicket


class ImmutablePaymentArtifactAdmin(admin.ModelAdmin):
    list_per_page = 30

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaymentWebhookEvent)
class PaymentWebhookEventAdmin(ImmutablePaymentArtifactAdmin):
    list_display = (
        "provider_reference",
        "payment_status",
        "local_reference",
        "state",
        "attempts",
        "verified_at",
        "processed_at",
    )
    list_filter = ("provider", "payment_status", "state", "created_at")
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
        "last_error_code",
        "verified_at",
        "processed_at",
        "created_at",
        "updated_at",
    )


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
