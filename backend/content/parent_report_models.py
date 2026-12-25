"""Parents who may receive a student's progress reports, the reports, and what the student did."""

import secrets

from django.db import models

from .models import StudentRecord, TimeStampedModel


def new_token():
    return secrets.token_urlsafe(24)


class ParentContact(TimeStampedModel):
    """The one parent or guardian of a student. Nothing about the student is sent until they agree."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for the parent to agree"
        CONFIRMED = "confirmed", "Agreed, gets reports"
        STOPPED = "stopped", "Stopped by the parent"
        REMOVED = "removed", "Removed by the student"

    student = models.OneToOneField(StudentRecord, related_name="parent_contact", on_delete=models.CASCADE)
    name = models.CharField("parent's name", max_length=120, blank=True)
    email = models.EmailField("parent's email", blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.WAITING, db_index=True)
    # Opens the parent's own page, where they agree or stop. A new address gets a new one.
    token = models.CharField(max_length=64, unique=True, default=new_token, editable=False)
    asked_at = models.DateTimeField("last asked", blank=True, null=True, editable=False)
    times_asked = models.PositiveSmallIntegerField(default=0, editable=False)
    addresses_given = models.PositiveSmallIntegerField(default=1, editable=False)
    confirmed_at = models.DateTimeField("agreed", blank=True, null=True, editable=False)
    stopped_at = models.DateTimeField("stopped", blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "parent"

    def __str__(self) -> str:
        return f"{self.name or 'Parent'} of {self.student.first_name} {self.student.last_name}"


class ProgressReport(TimeStampedModel):
    """One student's report for two weeks, kept with the figures it was sent with."""

    student = models.ForeignKey(StudentRecord, related_name="progress_reports", on_delete=models.CASCADE)
    period_start = models.DateField("first day", db_index=True)
    figures = models.JSONField(editable=False)
    emailed_to = models.EmailField(blank=True)
    emailed_at = models.DateTimeField(blank=True, null=True)
    last_error = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["-period_start", "student_id"]
        verbose_name = "parent progress report"
        constraints = [models.UniqueConstraint(fields=("student", "period_start"), name="progress_report_unique")]

    @property
    def reference(self) -> str:
        return f"SPR-{self.period_start:%Y%m%d}-{self.student_id}"

    def __str__(self) -> str:
        return self.reference


class StudentActivity(models.Model):
    """Something a student opened on one day. Only for things no other record keeps, and deleted after 90 days."""

    class Kind(models.TextChoices):
        VISIT = "visit", "Used the website"
        LESSON = "lesson", "Opened a lesson"
        FILE = "file", "Opened a study file"
        RECORDING = "recording", "Opened a class recording"
        VIDEO = "video", "Opened a requested video"

    student = models.ForeignKey(StudentRecord, related_name="activity", on_delete=models.CASCADE)
    day = models.DateField(db_index=True)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    item = models.CharField(max_length=420, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("student", "day", "kind", "item"), name="student_activity_once")]
