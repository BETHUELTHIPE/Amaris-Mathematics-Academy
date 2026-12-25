"""Every tutor who works, or has worked, for the academy."""

from django.conf import settings
from django.db import models
from django.utils import timezone

from .models import TimeStampedModel, register_number


class TutorRecord(TimeStampedModel):
    """One approved tutor. The details are kept here even if their sign-in account is later deleted."""

    tutor_number = models.CharField(max_length=20, unique=True, null=True, editable=False)
    tutor = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        related_name="tutor_record",
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        verbose_name="sign-in account",
    )
    name = models.CharField(max_length=310, editable=False)
    email = models.EmailField(blank=True, editable=False)
    joined_at = models.DateTimeField("joined", default=timezone.now, editable=False)
    left_at = models.DateTimeField("left", null=True, blank=True, editable=False)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name_plural = "registered tutors"

    def save(self, *args, **kwargs):
        adding = self._state.adding
        super().save(*args, **kwargs)
        if adding and not self.tutor_number:
            self.tutor_number = register_number("TUT", self.joined_at, self.pk)
            type(self).objects.filter(pk=self.pk).update(tutor_number=self.tutor_number)

    def __str__(self) -> str:
        return f"{self.name} ({self.tutor_number})"
