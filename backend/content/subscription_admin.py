"""Readonly Sandbox subscription and included-session request queues in Django Admin."""

from django.contrib import admin

from .subscription_models import CurriculumSubscription, IncludedSessionRequest


class SandboxSubscriptionAuditAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CurriculumSubscription)
class SubscriptionAdmin(SandboxSubscriptionAuditAdmin):
    list_display = ("reference", "curriculum", "months", "status", "ends_at")
    list_filter = ("status", "curriculum")
    search_fields = ("reference",)
    fields = ("reference", "student", "curriculum", "months", "status", "amount", "starts_at", "ends_at")


@admin.register(IncludedSessionRequest)
class IncludedSessionRequestAdmin(SandboxSubscriptionAuditAdmin):
    list_display = ("subscription", "preferred_start", "week_start", "ordinal")
    list_select_related = ("subscription",)
    list_filter = ("week_start",)
    search_fields = ("subscription__reference",)
    fields = ("subscription", "preferred_start", "week_start", "ordinal")
