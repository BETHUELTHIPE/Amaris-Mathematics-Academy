from django.db import models


class AssistantProfile(models.Model):
    """Private onboarding record bound to the verified academy account."""

    owner_id = models.UUIDField(primary_key=True, editable=False)
    first_name = models.CharField(max_length=80)
    surname = models.CharField(max_length=80)
    email = models.EmailField()
    south_african = models.BooleanField()
    province = models.CharField(max_length=32, blank=True, default="")
    consent_version = models.CharField(max_length=24)
    accepted_at = models.DateTimeField()


class AssistantTurn(models.Model):
    """One completed exchange, recorded atomically with its retry key."""

    profile = models.ForeignKey(AssistantProfile, on_delete=models.CASCADE, related_name="turns")
    request_id = models.UUIDField()
    question = models.CharField(max_length=1200)
    answer = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["profile", "request_id"], name="assistant_turn_retry_unique"),
        ]
        indexes = [models.Index(fields=["profile", "-id"], name="assistant_turn_profile_idx")]
