"""Private Cape Town database backups; no cloud work until explicitly enabled."""

import base64
import hashlib
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from .models import BackupLog

REGION = "af-south-1"
SAST = ZoneInfo("Africa/Johannesburg")
MAX_BYTES = 5_000_000_000
RUN_LEASE = timedelta(hours=2)
logger = logging.getLogger(__name__)


class BackupError(Exception):
    """Only fixed codes are safe for persisted/uploaded diagnostics."""


def yes(name):
    return os.getenv(name, "").lower() == "true"


def env(name):
    return os.getenv(name, "").strip()


@dataclass(frozen=True)
class Target:
    source_account: str
    owner: str
    bucket: str
    kms_key: str
    retention: int

    @classmethod
    def checked(cls):
        if not yes("SCHOOL_BACKUPS_ENABLED") or not yes(
            "SCHOOL_BACKUP_RESIDENCY_ATTESTED"
        ):
            raise BackupError("backup_not_approved")
        if env("AWS_REGION") != REGION or env("AWS_DEFAULT_REGION") not in ("", REGION):
            raise BackupError("wrong_backup_task_region")
        source, owner = (
            env("SCHOOL_BACKUP_SOURCE_ACCOUNT"),
            env("SCHOOL_BACKUP_ACCOUNT"),
        )
        bucket, key = env("SCHOOL_BACKUP_BUCKET"), env("SCHOOL_BACKUP_KMS_ARN")
        if (
            not (re.fullmatch(r"\d{12}", source) and re.fullmatch(r"\d{12}", owner))
            or source == owner
        ):
            raise BackupError("backup_requires_separate_account")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
            raise BackupError("invalid_backup_bucket")
        if not re.fullmatch(rf"arn:aws:kms:{REGION}:{owner}:key/[0-9a-f-]{{36}}", key):
            raise BackupError("invalid_backup_key")
        try:
            retention = int(env("BACKUP_RETENTION_DAYS") or 35)
        except ValueError:
            raise BackupError("invalid_backup_retention") from None
        if not 35 <= retention <= 365:
            raise BackupError("invalid_backup_retention")
        return cls(source, owner, bucket, key, retention)


def s3_client(target):
    session = boto3.Session(region_name=REGION)
    config = Config(
        connect_timeout=5,
        read_timeout=90,
        retries={"mode": "standard", "max_attempts": 2},
    )
    account = session.client("sts", config=config).get_caller_identity()["Account"]
    if account != target.source_account:
        raise BackupError("unexpected_task_account")
    client = session.client("s3", config=config)
    identity = {"Bucket": target.bucket, "ExpectedBucketOwner": target.owner}
    if client.get_bucket_location(**identity)["LocationConstraint"] != REGION:
        raise BackupError("unexpected_backup_region")
    lock = client.get_object_lock_configuration(**identity)["ObjectLockConfiguration"]
    versioned = client.get_bucket_versioning(**identity).get("Status") == "Enabled"
    retention = lock.get("Rule", {}).get("DefaultRetention", {})
    block = client.get_public_access_block(**identity).get(
        "PublicAccessBlockConfiguration", {}
    )
    if not (
        versioned
        and lock.get("ObjectLockEnabled") == "Enabled"
        and retention.get("Mode") == "GOVERNANCE"
        and retention.get("Days") == target.retention
        and len(block) == 4
        and all(block.values())
    ):
        raise BackupError("backup_bucket_controls_unverified")
    return client


def child_environment():
    path = os.defpath + ":/usr/local/bin"
    directory = env("SCHOOL_BACKUP_PG_BIN_DIR")
    if directory:
        if (
            not re.fullmatch(r"/[A-Za-z0-9_./-]+", directory)
            or not Path(directory).is_dir()
        ):
            raise BackupError("invalid_postgresql_binary_directory")
        path = directory + ":" + path
    return {"PATH": path, "LC_ALL": "C"}


def pg_env():
    db = settings.DATABASES.get(env("SCHOOL_BACKUP_DB_ALIAS") or "default", {})
    host = str(db.get("HOST", "")).casefold()
    name = str(db.get("NAME", ""))
    ca = Path(env("SCHOOL_BACKUP_DB_CA_FILE") or "/nonexistent")
    user, password = (
        env("SCHOOL_BACKUP_PGDUMP_USER"),
        os.getenv("SCHOOL_BACKUP_PGDUMP_PASSWORD", ""),
    )
    if (
        db.get("ENGINE") != "django.db.backends.postgresql"
        or not re.fullmatch(r"[a-z0-9.-]+", host)
        or host != env("SCHOOL_BACKUP_DB_EXPECTED_HOST").casefold()
        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", name)
        or name != env("SCHOOL_BACKUP_DB_EXPECTED_NAME")
        or not ca.is_absolute()
        or not ca.is_file()
        or not user
        or not password
    ):
        raise BackupError("unverified_postgresql_source")
    port = str(db.get("PORT") or 5432)
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise BackupError("invalid_postgresql_port")
    return {
        **child_environment(),
        "PGHOST": host,
        "PGPORT": port,
        "PGDATABASE": name,
        "PGUSER": user,
        "PGPASSWORD": password,
        "PGSSLMODE": "verify-full",
        "PGSSLROOTCERT": str(ca),
        "PGOPTIONS": "-c default_transaction_read_only=on",
        "PGCONNECT_TIMEOUT": "8",
    }


def run(argv, *, environment, timeout, code):
    try:
        subprocess.run(
            argv,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        raise BackupError(code) from None


def create_dump(path):
    run(
        [
            "pg_dump",
            "--format=custom",
            "--no-password",
            "--no-privileges",
            "--no-owner",
            "--no-tablespaces",
            "--lock-wait-timeout=5s",
            "--file",
            str(path),
        ],
        environment=pg_env(),
        timeout=1800,
        code="postgres_dump_failed",
    )


def digest(path):
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            size += len(chunk)
            if size > MAX_BYTES:
                raise BackupError("backup_exceeds_single_put_limit")
            h.update(chunk)
    if not size:
        raise BackupError("empty_dump")
    return h.hexdigest(), size


def staged_object(path, *, client, target, day):
    hex_digest, size = digest(path)
    key = f"backups/db/{day.isoformat()}.dump"
    identity = {
        "Bucket": target.bucket,
        "ExpectedBucketOwner": target.owner,
        "Key": key,
    }
    written_version = ""
    try:
        with path.open("rb") as content:
            result = client.put_object(
                **identity,
                Body=content,
                ContentType="application/octet-stream",
                ContentLength=size,
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=base64.b64encode(bytes.fromhex(hex_digest)).decode(),
                Metadata={"sha256": hex_digest, "backup-date": day.isoformat()},
                ServerSideEncryption="aws:kms",
                SSEKMSKeyId=target.kms_key,
                IfNoneMatch="*",
            )
        written_version = result.get("VersionId", "")
        if not written_version or written_version == "null":
            raise BackupError("backup_version_unverified")
    except ClientError as exc:
        if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
            raise BackupError("backup_upload_failed") from None
        # A preceding run may have uploaded before its database status committed.
        # The per-day key is immutable; verify that exact protected object.
    args = dict(identity)
    if written_version:
        args["VersionId"] = written_version
    head = client.head_object(**args)
    stored_digest = head.get("Metadata", {}).get("sha256", "")
    retained_until = head.get("ObjectLockRetainUntilDate")
    version = head.get("VersionId", "")
    stored_size = head.get("ContentLength", 0)
    if not (
        re.fullmatch(r"[0-9a-f]{64}", stored_digest)
        and 0 < stored_size <= MAX_BYTES
        and version
        and version != "null"
        and len(version) <= 1024
        and head.get("Metadata", {}).get("backup-date") == day.isoformat()
        and head.get("ServerSideEncryption") == "aws:kms"
        and head.get("SSEKMSKeyId") == target.kms_key
        and head.get("ObjectLockMode") == "GOVERNANCE"
        and retained_until is not None
        and retained_until > timezone.now() + timedelta(days=target.retention - 1)
        and (
            not written_version
            or (
                stored_digest == hex_digest
                and stored_size == size
                and version == written_version
            )
        )
    ):
        raise BackupError("backup_object_controls_unverified")
    return key, version, stored_digest, stored_size


def claim(operation, day):
    now = timezone.now()
    with transaction.atomic():
        row, created = BackupLog.objects.select_for_update().get_or_create(
            operation=operation,
            local_date=day,
            defaults={"started_at": now},
        )
        if not created:
            if row.status == BackupLog.Status.SUCCEEDED or (
                row.status == BackupLog.Status.RUNNING
                and now - row.started_at <= RUN_LEASE
            ):
                return None
            row.started_at = now
            row.finished_at = None
            row.status = BackupLog.Status.RUNNING
            row.failure_code = ""
            row.save(
                update_fields=("started_at", "finished_at", "status", "failure_code")
            )
        return row


def finish(attempt, *, key="", version="", sha="", size=0, failure=""):
    count = BackupLog.objects.filter(
        pk=attempt.pk,
        started_at=attempt.started_at,
        status=BackupLog.Status.RUNNING,
    ).update(
        finished_at=timezone.now(),
        object_key=key,
        version=version,
        sha256=sha,
        byte_count=size,
        status=BackupLog.Status.FAILED if failure else BackupLog.Status.SUCCEEDED,
        failure_code=failure,
    )
    if count != 1:
        raise BackupError("backup_run_lease_changed")


def warn_admins(day, operation):
    if not yes("SCHOOL_BACKUP_ALERTS_ENABLED"):
        return
    active = (
        get_user_model()
        .objects.filter(is_active=True, is_superuser=True)
        .exclude(email="")
    )
    override = env("SCHOOL_BACKUP_ALERT_EMAILS")
    opted = {
        address.strip().casefold() for address in override.split(",") if address.strip()
    }
    seen = set()
    for address in active.values_list("email", flat=True):
        address = address.strip()
        normalized = address.casefold()
        if normalized in seen or (override and normalized not in opted):
            continue
        try:
            validate_email(address)
        except ValidationError:
            continue
        seen.add(normalized)
        message = EmailMultiAlternatives(
            "Amaris school database recovery check failed",
            f"Amaris Mathematics Academy\n\n{operation} failed for {day.isoformat()} (South Africa). "
            "Review the read-only Backup logs in Django Admin. No database data is included.",
            settings.DEFAULT_FROM_EMAIL,
            [address],
        )
        try:
            message.send()
        except Exception:  # noqa: BLE001 - SMTP errors can disclose private details.
            logger.error("School backup alert was not confirmed.")


def nightly_backup(*, client_factory=None, make_dump=None):
    target = (
        Target.checked()
    )  # Never access storage, database or a subprocess when disabled.
    day = timezone.localtime(timezone.now(), SAST).date()
    attempt = claim(BackupLog.Operation.BACKUP, day)
    if attempt is None:
        return False
    try:
        client = (client_factory or s3_client)(target)
        with tempfile.TemporaryDirectory(prefix="school-dump-") as work:
            # TemporaryDirectory is mode 0700. Deploy on approved encrypted ephemeral storage.
            path = Path(work) / "archive.dump"
            path.touch(mode=0o600, exist_ok=False)
            (make_dump or create_dump)(path)
            key, version, sha, size = staged_object(
                path, client=client, target=target, day=day
            )
        finish(attempt, key=key, version=version, sha=sha, size=size)
    except Exception as exc:  # noqa: BLE001 - Never emit driver or provider details.
        code = str(exc) if isinstance(exc, BackupError) else "backup_operation_failed"
        finish(attempt, failure=code)
        warn_admins(day, "Nightly backup")
        raise BackupError(code) from None
    return True
