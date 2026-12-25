from django import forms
from django.contrib import admin, messages
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .admin_invoices import ArchivedInvoiceAdminMixin
from .payment_models import Invoice, NotificationOutbox, PaymentWebhookEvent, Refund, ServiceTicket, StudentAlert
from .services.payment_alerts import payments_needing_attention, reason_in_words
from .services.refunds import RefundError, check_refund, record_refund, refundable_events, tutor_already_paid
from .services.student_alerts import find_order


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
        "refund_link",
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

    @admin.display(description="Refund")
    def refund_link(self, obj):
        refund = Refund.objects.filter(event=obj).first()
        if refund:
            return format_html(
                '<a href="{}">R{} refunded on {}</a>',
                reverse("admin:content_refund_change", args=[refund.pk]),
                refund.amount,
                f"{refund.refunded_on:%d %B %Y}",
            )
        if not refundable_events().filter(pk=obj.pk).exists():
            return "PayFast has not confirmed that this was paid."
        return format_html(
            '<a href="{}?event={}">Record a refund made in PayFast</a>', reverse("admin:content_refund_add"), obj.pk
        )

    def get_search_results(self, request, queryset, search_term):
        queryset, distinct = super().get_search_results(request, queryset, search_term)
        if request.GET.get("model_name") == "refund":
            queryset = queryset.filter(pk__in=refundable_events().values("pk"))
        return queryset, distinct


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


class RefundForm(forms.ModelForm):
    class Meta:
        model = Refund
        fields = ("event", "amount", "refunded_on", "closes_order", "note")
        help_texts = {
            "event": (
                "Refund the student in your PayFast account first. This page does not send any money. "
                "Saving tells the student by email and on their dashboard, and cannot be undone."
            )
        }

    def clean_refunded_on(self):
        day = self.cleaned_data["refunded_on"]
        if day > timezone.localdate():
            raise forms.ValidationError("Refund the student in PayFast first, then record it here.")
        return day

    def clean(self):
        cleaned = super().clean()
        event, amount = cleaned.get("event"), cleaned.get("amount")
        if event and not refundable_events().filter(pk=event.pk).exists():
            self.add_error("event", "This payment was already refunded, or PayFast never confirmed it.")
        elif event and amount is not None:
            try:
                check_refund(event, amount)
            except RefundError as exc:
                self.add_error("amount", str(exc))
        return cleaned


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    """Refunds are recorded once and never edited, because the student is told straight away."""

    form = RefundForm
    list_display = ("order_reference", "student", "amount", "refunded_on", "closes_order", "recorded_by")
    list_filter = ("refunded_on", "closes_order")
    search_fields = ("order_reference", "event__provider_reference", "student__email", "note")
    autocomplete_fields = ("event",)
    list_per_page = 30
    fieldsets = (
        (
            None,
            {
                "fields": ("event", "amount", "refunded_on", "closes_order", "note"),
            },
        ),
    )

    def get_fieldsets(self, request, obj=None):
        if obj is None:
            return self.fieldsets
        return ((None, {"fields": ("order_reference", "student", *self.fieldsets[0][1]["fields"], "recorded_by")}),)

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        event = str(initial.get("event", ""))
        payment = refundable_events().filter(pk=event).first() if event.isdecimal() else None
        order = find_order(payment.local_reference) if payment else None
        if order:
            initial["amount"] = order.amount
        return initial

    def save_model(self, request, obj, form, change):
        obj.recorded_by = request.user
        record_refund(obj)
        if tutor_already_paid(obj):
            self.message_user(
                request,
                "The tutor was already paid for this order. The website does not take that money back.",
                messages.WARNING,
            )

    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
