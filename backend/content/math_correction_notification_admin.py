"""Superuser-only readiness notification operations, without recipients."""

from django.contrib import admin

from .math_correction_notification_models import MathCorrectionReadyNotice


@admin.register(MathCorrectionReadyNotice)
class MathCorrectionReadyNoticeAdmin(admin.ModelAdmin):
    list_display = ("audience", "state", "reason", "attempts", "created_at", "sent_at")
    list_filter = ("state", "audience")
    fields = ("audience", "state", "reason", "attempts", "created_at", "available_at", "claim_at", "sent_at")
    readonly_fields = fields
    ordering = ("-created_at",)

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_staff and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
