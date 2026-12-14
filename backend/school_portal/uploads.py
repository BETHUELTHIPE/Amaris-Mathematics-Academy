import hashlib
import hmac
import re
from pathlib import PurePath
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import IntegrityError, transaction
from django.db.models.functions import Lower
from django.utils import timezone

from content.models import StudentRecord

from .csv_backup_notice import report_csv_upload_failure
from .models import GradeLevel, LearnerEnrollment, SchoolMember, UploadJob
from .validation import MAX_BYTES, UploadFormatError, validate_csv, xlsx_as_csv

SAST = ZoneInfo("Africa/Johannesburg")


def require_access(user, school):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    if not school.approved_at or not school.exam_body_verified_at:
        raise PermissionDenied
    if user.is_staff and user.has_perm("school_portal.add_uploadjob"):
        return True
    membership = SchoolMember.objects.filter(
        school=school,
        user=user,
        active=True,
        verified_at__isnull=False,
        email__iexact=user.email,
    )
    if not school.approved_at or not membership.exists():
        raise PermissionDenied
    return False


def upload_storage():
    if "uploads" not in settings.STORAGES:
        raise UploadFormatError("upload_storage_not_configured")
    return storages["uploads"]


def _terminal(job, *, status, errors=(), total=0, created=0):
    job.status = status
    job.errors = list(errors)
    job.total_rows = total
    job.created_count = created
    job.rejected_count = total if status == UploadJob.Status.FAILED else 0
    job.finished_at = timezone.now() if status in (UploadJob.Status.FAILED, UploadJob.Status.SUCCEEDED) else None
    job.save(update_fields=("status", "errors", "total_rows", "created_count", "rejected_count", "finished_at"))
    return job


def _data_for_validation(job, blob):
    levels = GradeLevel.objects.filter(exam_body=job.school.exam_body, active=True)
    result = validate_csv(blob, levels=levels, as_of=job.created_at.astimezone(SAST).date())
    emails = [row["learner_email"] for row in result.rows if row["learner_email"]]
    existing = set(
        LearnerEnrollment.objects.annotate(normalized=Lower("learner_email"))
        .filter(normalized__in=emails)
        .values_list("normalized", flat=True)
    )
    existing.update(
        StudentRecord.objects.annotate(normalized=Lower("email"))
        .filter(normalized__in=emails)
        .values_list("normalized", flat=True)
    )
    # The database's unique indexes are authoritative at commit. This read gives preview feedback.
    existing_ids = {
        (first.casefold(), last.casefold(), dob)
        for first, last, dob in LearnerEnrollment.objects.filter(school=job.school).values_list(
            "first_name",
            "last_name",
            "date_of_birth",
        )
    }
    if existing or existing_ids:
        result = validate_csv(
            blob,
            levels=levels,
            as_of=job.created_at.astimezone(SAST).date(),
            existing_emails={e.casefold() for e in existing},
            existing_identities=existing_ids,
        )
    return result


def intake(*, school, uploader, file, consent, storage=None):
    on_behalf = require_access(uploader, school)
    if consent is not True:
        raise UploadFormatError("guardian_attestation_required")
    filename = PurePath(file.name.replace("\\", "/")).name
    ext = PurePath(filename).suffix.casefold()
    if ext not in {".csv", ".xlsx"} or int(file.size) > MAX_BYTES:
        raise UploadFormatError("unsupported_file_or_size")
    blob = file.read(MAX_BYTES + 1)
    if len(blob) > MAX_BYTES:
        raise UploadFormatError("unsupported_file_or_size")
    if not re.fullmatch(r"[0-9A-Za-z_-]{3,48}", school.identifier):
        raise UploadFormatError("invalid_school_storage_identifier")
    job = UploadJob.objects.create(
        school=school,
        uploaded_by=uploader,
        on_behalf=on_behalf,
        original_filename=filename[:255],
        consent_version="guardian-attestation-v1",
        consent_at=timezone.now(),
        sha256=hashlib.sha256(blob).hexdigest(),
    )
    stem = f"school-uploads/schools/{school.identifier}/{job.id}"
    try:
        storage = storage if storage is not None else upload_storage()
        key = f"{stem}/original{ext}"
        if storage.save(key, ContentFile(blob)) != key:
            raise RuntimeError("unexpected_storage_key")
        job.original_key = key
        job.save(update_fields=("original_key",))
    except Exception:
        failed = _terminal(job, status=UploadJob.Status.FAILED, errors=[{"row": 0, "code": "storage_unavailable"}])
        if ext == ".csv":
            transaction.on_commit(lambda: report_csv_upload_failure(failed, "storage_unavailable"))
        return failed
    if ext == ".xlsx":
        try:
            blob = xlsx_as_csv(blob)
        except Exception:
            return _terminal(job, status=UploadJob.Status.FAILED, errors=[{"row": 1, "code": "invalid_workbook"}])
        try:
            key = f"{stem}/converted.csv"
            if storage.save(key, ContentFile(blob)) != key:
                raise RuntimeError("unexpected_storage_key")
            job.converted_key, job.converted_sha256 = key, hashlib.sha256(blob).hexdigest()
            job.save(update_fields=("converted_key", "converted_sha256"))
        except Exception:
            failed = _terminal(
                job, status=UploadJob.Status.FAILED, errors=[{"row": 0, "code": "conversion_storage_failed"}]
            )
            transaction.on_commit(lambda: report_csv_upload_failure(failed, "conversion_storage_failed"))
            return failed
    result = _data_for_validation(job, blob)
    return _terminal(
        job,
        status=UploadJob.Status.FAILED if result.errors else UploadJob.Status.PREVIEW,
        errors=result.errors,
        total=result.total,
    )


def confirm(*, job_id, confirmer, dispatch):
    with transaction.atomic():
        job = UploadJob.objects.select_for_update().select_related("school").get(pk=job_id)
        require_access(confirmer, job.school)
        if job.status == UploadJob.Status.PREVIEW:
            job.status = UploadJob.Status.QUEUED
            job.confirmed_by = confirmer
            job.confirmed_at = timezone.now()
            job.save(update_fields=("status", "confirmed_by", "confirmed_at"))
        elif job.status != UploadJob.Status.QUEUED:
            return job
        # If delivery fails, the confirmed job stays retryable. The worker is idempotent.
        transaction.on_commit(lambda: dispatch(str(job.pk)))
        return job


def process(job_id, *, storage=None):
    job = UploadJob.objects.select_related("school", "confirmed_by").get(pk=job_id)
    if job.status != UploadJob.Status.QUEUED or not job.confirmed_at:
        return job
    key, digest = (job.converted_key, job.converted_sha256) if job.converted_key else (job.original_key, job.sha256)
    try:
        if not key.startswith(f"school-uploads/schools/{job.school.identifier}/{job.pk}/"):
            raise UploadFormatError("invalid_object_key")
        storage = storage if storage is not None else upload_storage()
        with storage.open(key, "rb") as f:
            blob = f.read(MAX_BYTES + 1)
        if len(blob) > MAX_BYTES or not hmac.compare_digest(hashlib.sha256(blob).hexdigest(), digest):
            raise UploadFormatError("checksum_mismatch")
        transport_error = None
    except Exception:
        transport_error = "upload_unavailable_or_changed"
    with transaction.atomic():
        job = UploadJob.objects.select_for_update(of=("self",)).select_related("school", "confirmed_by").get(pk=job_id)
        if job.status != UploadJob.Status.QUEUED:
            return job
        try:
            require_access(job.confirmed_by, job.school)
        except PermissionDenied:
            return _terminal(
                job,
                status=UploadJob.Status.FAILED,
                total=job.total_rows,
                errors=[{"row": 0, "code": "confirmation_access_revoked"}],
            )
        if transport_error:
            return _terminal(
                job, status=UploadJob.Status.FAILED, total=job.total_rows, errors=[{"row": 0, "code": transport_error}]
            )
        result = _data_for_validation(job, blob)
        if result.errors:
            return _terminal(job, status=UploadJob.Status.FAILED, total=result.total, errors=result.errors)
        try:
            with transaction.atomic():
                LearnerEnrollment.objects.bulk_create(
                    [LearnerEnrollment(school=job.school, upload=job, **r) for r in result.rows],
                    batch_size=250,
                )
        except IntegrityError:
            return _terminal(
                job,
                status=UploadJob.Status.FAILED,
                total=result.total,
                errors=[{"row": 0, "code": "duplicate_or_changed_since_preview"}],
            )
        return _terminal(job, status=UploadJob.Status.SUCCEEDED, total=result.total, created=len(result.rows))
