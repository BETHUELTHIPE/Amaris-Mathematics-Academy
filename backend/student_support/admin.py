from django.contrib import admin

from .models import StudentSupportThread, StudentSupportTurn


class PrivateStudentSupportAdmin(admin.ModelAdmin):
    actions = None

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StudentSupportThread)
class StudentSupportThreadAdmin(PrivateStudentSupportAdmin):
    list_display = ("student",)
    list_select_related = ("student",)
    search_fields = ("student__email",)
    fields = readonly_fields = ("student",)


@admin.register(StudentSupportTurn)
class StudentSupportTurnAdmin(PrivateStudentSupportAdmin):
    list_display = ("student", "kind", "outcome", "created_at")
    list_filter = ("kind", "outcome")
    search_fields = ("message", "thread__student__email")
    list_select_related = ("thread", "thread__student")
    ordering = ("-created_at",)
    fields = readonly_fields = ("student", "kind", "message", "reply", "outcome", "created_at")

    @admin.display(description="Student")
    def student(self, obj):
        return obj.thread.student
