from uuid import uuid4

from django.db import models


class StudentSupportThread(models.Model):
    student = models.OneToOneField("content.StudentRecord", on_delete=models.CASCADE)
    generation = models.UUIDField(default=uuid4, editable=False)
    revision = models.PositiveBigIntegerField(default=0)


class StudentSupportTurn(models.Model):
    class Kind(models.TextChoices):
        COMPLAINT = "complaint", "Complaint"
        SUGGESTION = "suggestion", "Suggestion"

    class Outcome(models.TextChoices):
        SATISFIED = "satisfied", "Satisfied"
        UNHAPPY = "unhappy", "Still unhappy"

    thread = models.ForeignKey(StudentSupportThread, on_delete=models.CASCADE, related_name="turns")
    request_id = models.UUIDField()
    kind = models.CharField(max_length=10, choices=Kind.choices)
    message = models.CharField(max_length=1200)
    reply = models.TextField()
    outcome = models.CharField(max_length=9, choices=Outcome.choices, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("thread", "request_id"), name="support_turn_request_unique"),
        ]
        indexes = [models.Index(fields=("thread", "-id"), name="support_turn_history_idx")]
