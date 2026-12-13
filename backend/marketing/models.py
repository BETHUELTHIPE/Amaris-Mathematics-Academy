from django.core.validators import MaxLengthValidator, URLValidator
from django.db import models


class CampaignBrief(models.Model):
    class Audience(models.TextChoices):
        PARENTS = "parents", "Parents and guardians"
        STUDENTS = "students", "Students"
        BOTH = "both", "Parents and students"

    class Video(models.TextChoices):
        NO = "no", "No video"
        YES = "yes", "Include a video storyboard"

    title = models.CharField(max_length=100)
    campaign_date = models.DateField(
        null=True, blank=True, help_text="Planning date only. Does not schedule or send anything."
    )
    programme = models.CharField(max_length=100, blank=True)
    lesson_details = models.TextField(
        blank=True,
        validators=[MaxLengthValidator(400)],
        help_text="Approved benefits and lesson details only. Do not enter personal or student information.",
    )
    lesson_schedule = models.CharField(max_length=160, blank=True)
    price_or_offer = models.CharField(
        max_length=100, blank=True, help_text="Use the verified amount or write 'No offer'."
    )
    registration_url = models.URLField(max_length=300, blank=True, validators=[URLValidator(schemes=["https"])])
    audience = models.CharField(max_length=12, choices=Audience.choices, blank=True)
    grade = models.CharField(max_length=75, blank=True)
    short_sms_pitch = models.CharField(
        max_length=100,
        blank=True,
        help_text="Optional shorter pitch for the SMS. The Register link and opt-out are added automatically.",
    )
    video_cycle = models.CharField(max_length=3, choices=Video.choices, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    reviewed_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ("-campaign_date", "-pk")
        verbose_name = "campaign brief"
        verbose_name_plural = "campaign briefs"

    def __str__(self):
        return self.title
