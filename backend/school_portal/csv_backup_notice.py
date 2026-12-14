"""Report a failed CSV upload without including the filename, address or row contents."""

import json
import logging
import os
import re

from django.conf import settings

logger = logging.getLogger(__name__)


def report_csv_upload_failure(job, reason):
    target = os.getenv("SCHOOLS_CSV_BACKUP_FAILURE_LAMBDA", "")
    if (
        getattr(settings, "SCHOOLS_DEPLOYMENT_ENV", "") != "staging"
        or os.getenv("AWS_REGION") != "eu-north-1"
        or not job.school.admin_email.casefold().endswith("@example.test")
        or reason not in {"storage_unavailable", "conversion_storage_failed"}
        or not re.fullmatch(r"arn:aws:lambda:eu-north-1:110156539003:function:amaris-staging-csv-archive", target)
    ):
        return
    try:
        import boto3
        from botocore.config import Config

        event = {"kind": "django-csv-upload-failed", "reference": job.pk.hex, "reason": reason}
        response = boto3.client(
            "lambda",
            region_name="eu-north-1",
            config=Config(
                connect_timeout=2,
                read_timeout=3,
                retries={"total_max_attempts": 1},
            ),
        ).invoke(FunctionName=target, InvocationType="Event", Payload=json.dumps(event).encode())
        if response.get("StatusCode") != 202:
            raise RuntimeError("Failed to queue CSV alert")
    except Exception:
        logger.warning("Could not queue a synthetic CSV upload failure alert.")
