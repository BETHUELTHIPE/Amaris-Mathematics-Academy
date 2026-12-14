"""Verified-superuser views; no new student-facing endpoints."""

from django.contrib import admin

from .student_ops_models import (
    StudentAccessEvent,
    StudentActivityAttempt,
    StudentActivityProfile,
    StudentActivityUpload,
    StudentAssessment,
    StudentLessonView,
    StudentVideoEvent,
)
from .tutor_ops_admin import OperationsView


@admin.register(StudentActivityProfile)
class StudentActivityProfileAdmin(OperationsView):
    list_display = ("student_id", "last_login_at", "created_at")
    fields = (
        "student",
        "name",
        "surname",
        "email",
        "date_of_birth",
        "grade",
        "exam_body",
        "institution_id",
        "profile_consent",
        "profile_payment",
        "date_joined",
        "last_login_at",
        "created_at",
        "updated_at",
        "deleted_at",
    )
    readonly_fields = fields

    @admin.display(description="Consent status / confirmed by / confirmed at")
    def profile_consent(self, obj):
        return " · ".join(str(x) for x in obj.consent_snapshot() if x is not None)

    @admin.display(description="Account status / paid through / sponsor ID")
    def profile_payment(self, obj):
        return " · ".join(str(x) for x in obj.payment_snapshot() if x is not None)


for model in (
    StudentAccessEvent,
    StudentActivityAttempt,
    StudentActivityUpload,
    StudentAssessment,
    StudentLessonView,
    StudentVideoEvent,
):
    admin.site.register(model, OperationsView)
