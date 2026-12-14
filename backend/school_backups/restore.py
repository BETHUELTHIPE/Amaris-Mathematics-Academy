"""Restore a trusted backup into a fresh Unix-socket-only PostgreSQL cluster."""

import hmac
import os
import re
import subprocess
import tempfile
from pathlib import Path

from django.utils import timezone

from .models import BackupLog
from .service import (
    MAX_BYTES,
    SAST,
    BackupError,
    Target,
    child_environment,
    claim,
    digest,
    finish,
    run,
    s3_client,
    warn_admins,
    yes,
)

RESTORE_DATABASE = "school_restore_check"
RESTORE_USER = "school_rehearsal"
CHECK_SCHEMA = """
SELECT EXISTS (
  SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = 'django_migrations'
) AND EXISTS (
  SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = 'school_portal_institution'
) AND EXISTS (
  SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = 'school_portal_learnerenrollment'
)
"""


def fetch_trusted_dump(path, row, *, client, target):
    expected_key = f"backups/db/{row.local_date.isoformat()}.dump"
    expected_digest = row.sha256
    if not (
        row.operation == BackupLog.Operation.BACKUP
        and row.status == BackupLog.Status.SUCCEEDED
        and row.object_key == expected_key
        and row.version
        and row.version != "null"
        and re.fullmatch(r"[0-9a-f]{64}", expected_digest)
        and 0 < row.byte_count <= MAX_BYTES
    ):
        raise BackupError("unverified_backup_record")
    result = client.get_object(
        Bucket=target.bucket,
        ExpectedBucketOwner=target.owner,
        Key=expected_key,
        VersionId=row.version,
    )
    body = result["Body"]
    try:
        if not (
            result.get("VersionId") == row.version
            and result.get("ServerSideEncryption") == "aws:kms"
            and result.get("SSEKMSKeyId") == target.kms_key
            and result.get("ContentLength") == row.byte_count
            and result.get("ObjectLockMode") == "GOVERNANCE"
            and hmac.compare_digest(
                result.get("Metadata", {}).get("sha256", ""), expected_digest
            )
        ):
            raise BackupError("backup_restore_metadata_mismatch")
        with path.open("wb") as file:
            total = 0
            for chunk in iter(lambda: body.read(1024 * 1024), b""):
                total += len(chunk)
                if total > row.byte_count:
                    raise BackupError("backup_restore_size_mismatch")
                file.write(chunk)
    finally:
        body.close()
    actual_digest, size = digest(path)
    if size != row.byte_count or not hmac.compare_digest(
        actual_digest, expected_digest
    ):
        raise BackupError("backup_restore_checksum_mismatch")


def local_test_cluster(archive, *, work):
    """No DSN, hostname, port, user or database arguments from an operator."""
    if os.geteuid() == 0:
        raise BackupError("restore_refuses_root")
    data, socket = work / "pgdata", work / "socket"
    socket.mkdir(mode=0o700)
    environment = {
        **child_environment(),
        "HOME": str(work),
        "PGHOST": str(socket),
        "PGPORT": "5432",
        "PGCONNECT_TIMEOUT": "5",
        "PGSSLMODE": "disable",
    }
    run(
        [
            "initdb",
            "--pgdata",
            str(data),
            "--username",
            "recovery_bootstrap",
            "--auth-local=trust",
            "--no-locale",
            "--encoding=UTF8",
        ],
        environment=environment,
        timeout=75,
        code="restore_initdb_failed",
    )
    # Socket path comes from a private mkdtemp directory; use no inherited libpq settings.
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", str(socket)):
        raise BackupError("restore_socket_path_untrusted")
    with (data / "postgresql.conf").open("a", encoding="utf-8") as config:
        config.write(
            f"\nlisten_addresses = ''\nunix_socket_directories = '{socket}'\n"
            "unix_socket_permissions = 0700\nlog_statement = 'none'\n"
        )
    try:
        run(
            [
                "pg_ctl",
                "--pgdata",
                str(data),
                "--log",
                str(work / "postgres.log"),
                "--wait",
                "start",
            ],
            environment=environment,
            timeout=85,
            code="restore_cluster_start_failed",
        )
        psql = ["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1"]
        run(
            psql
            + [
                "-U",
                "recovery_bootstrap",
                "-d",
                "postgres",
                "-c",
                "CREATE ROLE school_rehearsal LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT",
                "-c",
                "CREATE ROLE anon NOLOGIN",
                "-c",
                "CREATE ROLE authenticated NOLOGIN",
                "-c",
                "CREATE ROLE service_role NOLOGIN",
                "-c",
                "CREATE DATABASE school_restore_check WITH OWNER school_rehearsal TEMPLATE template0",
            ],
            environment=environment,
            timeout=30,
            code="restore_test_database_create_failed",
        )
        run(
            [
                "pg_restore",
                "-w",
                "-U",
                RESTORE_USER,
                "-d",
                RESTORE_DATABASE,
                "--single-transaction",
                "--exit-on-error",
                "--no-owner",
                "--no-privileges",
                "--no-tablespaces",
                str(archive),
            ],
            environment=environment,
            timeout=1800,
            code="restore_execution_failed",
        )
        result = subprocess.run(
            psql + ["-U", RESTORE_USER, "-d", RESTORE_DATABASE, "-Atc", CHECK_SCHEMA],
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=15,
            text=True,
        )
        if result.stdout.strip() != "t":
            raise BackupError("restore_school_schema_unverified")
    except (OSError, subprocess.SubprocessError):
        raise BackupError("restore_schema_check_failed") from None
    finally:
        if (data / "postmaster.pid").exists():
            run(
                [
                    "pg_ctl",
                    "--pgdata",
                    str(data),
                    "--wait",
                    "--mode",
                    "immediate",
                    "stop",
                ],
                environment=environment,
                timeout=45,
                code="restore_cluster_cleanup_failed",
            )


def rehearsed_restore(date=None, *, client_factory=None, cluster=None):
    if not yes("SCHOOL_BACKUP_RESTORE_ISOLATED"):
        raise BackupError("restore_environment_not_approved")
    target = Target.checked()
    backups = BackupLog.objects.filter(
        operation=BackupLog.Operation.BACKUP, status=BackupLog.Status.SUCCEEDED
    )
    if date is not None:
        backups = backups.filter(local_date=date)
    source = backups.order_by("-local_date").first()
    if source is None:
        raise BackupError("no_verified_backup_record")
    day = timezone.localtime(timezone.now(), SAST).date()
    attempt = claim(BackupLog.Operation.RESTORE, day)
    if attempt is None:
        return False
    try:
        client = (client_factory or s3_client)(target)
        with tempfile.TemporaryDirectory(prefix="school-restore-") as temp:
            work = Path(temp)
            path = work / "archive.dump"
            path.touch(mode=0o600, exist_ok=False)
            fetch_trusted_dump(path, source, client=client, target=target)
            (cluster or local_test_cluster)(path, work=work)
        finish(
            attempt,
            key=source.object_key,
            version=source.version,
            sha=source.sha256,
            size=source.byte_count,
        )
    except Exception as exc:  # noqa: BLE001 - Never emit driver or provider details.
        code = str(exc) if isinstance(exc, BackupError) else "restore_operation_failed"
        finish(attempt, failure=code)
        warn_admins(day, "Restore rehearsal")
        raise BackupError(code) from None
    return True
