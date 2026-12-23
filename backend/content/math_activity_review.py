"""Immutable review decisions for disputed formative classroom marks."""

import uuid

from django.conf import settings
from django.db import models


class MathActivityReview(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting review"
        CONFIRMED = "confirmed", "Mark confirmed"
        VOIDED = "voided", "Mark withdrawn"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    activity = models.OneToOneField("content.MathTutorActivity", on_delete=models.PROTECT, related_name="mark_review")
    reason = models.CharField(max_length=600)
    status = models.CharField(max_length=12, default=Status.PENDING, choices=Status.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="math_activity_decisions",
    )
    staff_note = models.CharField(max_length=600, blank=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "Classroom mark review"
        verbose_name_plural = "Classroom mark reviews"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status="pending", reviewed_at__isnull=True, reviewed_by__isnull=True)
                | models.Q(status__in=["confirmed", "voided"], reviewed_at__isnull=False, reviewed_by__isnull=False),
                name="math_activity_review_decision_fields",
            )
        ]


def mark_on_hold(activity):
    review = getattr(activity, "mark_review", None)
    return review is not None and review.status in (MathActivityReview.Status.PENDING, MathActivityReview.Status.VOIDED)
