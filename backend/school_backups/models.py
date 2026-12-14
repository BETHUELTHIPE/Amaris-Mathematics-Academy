from django.db import models


class BackupLog(models.Model):
    class Operation(models.TextChoices):
        BACKUP = "BACKUP", "Nightly backup"
        RESTORE = "RESTORE", "Restore rehearsal"

    class Status(models.TextChoices):
        RUNNING = "RUNNING", "Running"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"

    operation = models.CharField(max_length=10, choices=Operation.choices)
    local_date = models.DateField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.RUNNING
    )
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    object_key = models.CharField(max_length=128, blank=True)
    version = models.CharField(max_length=1024, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    byte_count = models.PositiveBigIntegerField(default=0)
    failure_code = models.CharField(max_length=48, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("operation", "local_date"), name="school_backup_once_per_day"
            ),
        )
        ordering = ("-local_date", "-pk")
