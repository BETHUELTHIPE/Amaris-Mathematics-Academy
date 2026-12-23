"""Private evidence records for guardian sharing, separate from academy signup."""

from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class MathTutorGuardianAuthorization(models.Model):
    class Basis(models.TextChoices):
        ADULT = "adult_opt_in", "Adult learner's verified opt-in"
        MINOR = "competent_person", "Verified competent-person authorization"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    student = models.ForeignKey("content.StudentRecord", on_delete=models.CASCADE)
    email = models.EmailField(blank=True)
    correction_notices_allowed = models.BooleanField(default=False)
    basis = models.CharField(max_length=20, choices=Basis.choices, blank=True)
    evidence_ref = models.UUIDField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("student",), condition=Q(closed_at__isnull=True), name="math_guardian_one_current"
            ),
        ]
