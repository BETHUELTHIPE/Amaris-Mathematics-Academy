"""Amaris superusers only; reviews never overwrite the AI mark or the student's original work."""

import base64

from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from rest_framework.exceptions import APIException

from .math_activity_review import MathActivityReview
from .math_tutor_vault import private_source
from .math_tutor_views import prepare_document


class DecisionForm(forms.ModelForm):
    class Meta:
        model = MathActivityReview
        fields = ("status", "staff_note")
        help_texts = {"staff_note": "The learner can see this note. Do not include anyone's private details."}

    def clean(self):
        data = super().clean()
        if data.get("status") not in (MathActivityReview.Status.CONFIRMED, MathActivityReview.Status.VOIDED):
            raise forms.ValidationError("Choose whether to confirm or withdraw this mark.")
        if not (data.get("staff_note") or "").strip():
            raise forms.ValidationError("Add a short learner-visible explanation.")
        return data


@admin.register(MathActivityReview)
class MathActivityReviewAdmin(admin.ModelAdmin):
    form = DecisionForm
    list_display = ("id", "status", "created_at", "reviewed_at")
    list_filter = ("status", "created_at")
    fields = (
        "activity_id_display",
        "initial_score",
        "reason",
        "readback",
        "photo_link",
        "created_at",
        "status",
        "staff_note",
        "reviewed_by",
        "reviewed_at",
    )
    readonly_fields = (
        "activity_id_display",
        "initial_score",
        "reason",
        "readback",
        "photo_link",
        "created_at",
        "reviewed_by",
        "reviewed_at",
    )

    def get_queryset(self, request):
        qs = super().get_queryset(request).select_related("activity")
        return qs if request.user.is_superuser else qs.none()

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and (obj is None or obj.status == MathActivityReview.Status.PENDING)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Activity reference")
    def activity_id_display(self, obj):
        return obj.activity_id

    @admin.display(description="Original AI mark")
    def initial_score(self, obj):
        return f"{obj.activity.earned_marks}/{obj.activity.possible_marks}"

    @admin.display(description="Questions, answer key and AI readings")
    def readback(self, obj):
        a = obj.activity
        return format_html(
            "<ol>{}</ol>",
            format_html_join(
                "",
                "<li>{}. {} • answer key: {} • read back: {}</li>",
                (
                    (r["number"], r["question"], r["answer"], read)
                    for r, read in zip(a.rubric, a.readings, strict=False)
                ),
            ),
        )

    @admin.display(description="Submitted worksheet")
    def photo_link(self, obj):
        if not obj.activity.photo_id:
            return "No source photo stored"
        return format_html(
            '<a href="{}">Open the original submission privately</a>',
            reverse("admin:content_mathactivityreview_photo", kwargs={"review_id": obj.pk}),
        )

    def get_urls(self):
        return [
            path(
                "<uuid:review_id>/photo/",
                self.admin_site.admin_view(self.photo),
                name="content_mathactivityreview_photo",
            )
        ] + super().get_urls()

    def photo(self, request, review_id):
        if not request.user.is_superuser:
            raise PermissionDenied()
        review = get_object_or_404(self.get_queryset(request).select_related("activity__student"), pk=review_id)
        if not review.activity.photo_id:
            return HttpResponse(status=404)
        try:
            with private_source(review.activity.student, review.activity.photo_id, staff_review=True) as (_, source):
                image, _pages = prepare_document(source)
            data = image.get("image_url", "")
            if not data.startswith("data:image/jpeg;base64,"):
                return HttpResponse(status=404)
            photo = base64.b64decode(data.split(",", 1)[1], validate=True)
        except (APIException, ValueError):
            return HttpResponse("The stored worksheet is temporarily unavailable.", status=503)
        return HttpResponse(
            photo,
            content_type="image/jpeg",
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            },
        )

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        if (
            not change
            or not request.user.is_superuser
            or not form.cleaned_data.get("staff_note", "").strip()
            or obj.status not in (MathActivityReview.Status.CONFIRMED, MathActivityReview.Status.VOIDED)
        ):
            raise PermissionDenied()
        decision = MathActivityReview.objects.select_for_update().get(pk=obj.pk)
        if decision.status != MathActivityReview.Status.PENDING:
            raise PermissionDenied("This review has already been decided.")
        obj.reviewed_by = request.user
        obj.reviewed_at = timezone.now()
        obj.staff_note = form.cleaned_data["staff_note"].strip()
        obj.save(update_fields=("status", "reviewed_at", "reviewed_by", "staff_note"))
