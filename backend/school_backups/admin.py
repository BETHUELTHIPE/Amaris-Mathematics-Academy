from django.contrib import admin

from .models import BackupLog


@admin.register(BackupLog)
class BackupLogAdmin(admin.ModelAdmin):
    list_display = (
        "local_date",
        "operation",
        "status",
        "byte_count",
        "started_at",
        "finished_at",
    )
    list_filter = ("status", "operation", "local_date")
    actions = None

    @staticmethod
    def allowed(request):
        return (
            request.user.is_active
            and request.user.is_superuser
            and bool(getattr(request.user, "is_verified", lambda: False)())
        )

    def has_module_permission(self, request):
        return self.allowed(request)

    def has_view_permission(self, request, obj=None):
        return self.allowed(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
