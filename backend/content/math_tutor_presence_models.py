"""Ephemeral workspace presence; no behavioural history is retained."""

from django.db import models


class MathTutorPresence(models.Model):
    student = models.OneToOneField(
        "content.StudentRecord", on_delete=models.CASCADE, primary_key=True, related_name="+"
    )
    last_seen = models.DateTimeField(db_index=True)
