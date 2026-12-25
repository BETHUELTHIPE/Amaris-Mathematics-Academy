"""The pages and files a signed-in student opened, and for how long. Deleted after 90 days."""

from django.db import models

from .models import StudentRecord


class StudentPageView(models.Model):
    """One stay on one page, or one file opened. The last time grows while the student stays."""

    student = models.ForeignKey(StudentRecord, related_name="page_views", on_delete=models.CASCADE)
    page = models.CharField(max_length=20)
    item = models.CharField(max_length=420, blank=True)
    opened_at = models.DateTimeField()
    last_seen_at = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [models.Index(fields=("student", "-last_seen_at"), name="student_page_view_latest")]
