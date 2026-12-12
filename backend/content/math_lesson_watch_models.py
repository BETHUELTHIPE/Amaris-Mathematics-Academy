from django.db import models


class MathLessonWatch(models.Model):
    asset = models.OneToOneField("content.MathTutorAsset", on_delete=models.CASCADE, related_name="classroom_watch")
    email_fingerprint = models.CharField(max_length=64, blank=True)
    duration_ms = models.PositiveIntegerField(default=0)
    prefix_ms = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField()
    last_advance_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    reminder_claimed_at = models.DateTimeField(null=True, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    congrats_claimed_at = models.DateTimeField(null=True, blank=True)
    congrats_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["last_advance_at"], name="math_watch_advance_idx")]
