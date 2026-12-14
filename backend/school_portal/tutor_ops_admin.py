"""Read-only operations records outside the verified-superuser profile editor."""

from django.contrib import admin

from .reports_admin import _authorized
from .tutor_ops_models import (
    TutorAccessEvent,
    TutorAssignment,
    TutorAttendance,
    TutorClassActivity,
    TutorHours,
    TutorLesson,
    TutorMarkedWork,
    TutorProfile,
    TutorSession,
    TutorStudentProgress,
    TutorVideo,
)
from .tutor_ops_services import video_view_count


class OperationsView(admin.ModelAdmin):
    list_filter = ("deleted_at",)

    def has_module_permission(self, request):
        return _authorized(request)

    def has_view_permission(self, request, obj=None):
        return _authorized(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TutorProfile)
class TutorProfileAdmin(OperationsView):
    list_display = ("name", "surname", "status", "last_login_at")
    list_filter = ("status", "deleted_at")
    readonly_fields = ("tutor_id", "date_joined", "last_login_at", "created_at", "updated_at", "deleted_at")
    search_fields = ("name", "surname", "email")

    def has_add_permission(self, request):
        return _authorized(request)

    def has_change_permission(self, request, obj=None):
        return _authorized(request) and (obj is None or obj.deleted_at is None)


@admin.register(TutorSession)
class TutorSessionAdmin(OperationsView):
    list_display = ("tutor", "subject", "scheduled_start", "status")
    list_filter = ("status", "deleted_at")
    list_select_related = ("tutor",)


@admin.register(TutorHours)
class TutorHoursAdmin(OperationsView):
    list_display = ("tutor", "date", "minutes", "source", "approval_status")
    list_filter = ("source", "approval_status", "deleted_at")
    list_select_related = ("tutor",)


@admin.register(TutorStudentProgress)
class TutorStudentProgressAdmin(OperationsView):
    list_display = ("student", "lesson", "status", "last_activity_at")
    list_filter = ("status", "deleted_at")
    list_select_related = ("student", "lesson")


@admin.register(TutorVideo)
class TutorVideoAdmin(OperationsView):
    readonly_fields = ("accepted_views",)

    @admin.display(description="Views from accepted student events")
    def accepted_views(self, obj):
        return video_view_count(obj)


for model in (TutorAccessEvent, TutorAssignment, TutorAttendance, TutorLesson, TutorClassActivity, TutorMarkedWork):
    admin.site.register(model, OperationsView)
