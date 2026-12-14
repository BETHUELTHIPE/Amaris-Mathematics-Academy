import base64
import hashlib
import io
import os
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import skipUnless
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.utils import timezone

from .models import BackupLog
from .restore import (
    CHECK_SCHEMA,
    fetch_trusted_dump,
    local_test_cluster,
    rehearsed_restore,
)
from .service import (
    BackupError,
    Target,
    child_environment,
    digest,
    nightly_backup,
    pg_env,
    run,
)

DATA = b"synthetic archive data only"
HASH = hashlib.sha256(DATA).hexdigest()
KMS = "arn:aws:kms:af-south-1:444455556666:key/12345678-aaaa-bbbb-cccc-0123456789ab"
CONFIG = {
    "AWS_REGION": "af-south-1",
    "SCHOOL_BACKUPS_ENABLED": "true",
    "SCHOOL_BACKUP_RESIDENCY_ATTESTED": "true",
    "SCHOOL_BACKUP_SOURCE_ACCOUNT": "111122223333",
    "SCHOOL_BACKUP_ACCOUNT": "444455556666",
    "SCHOOL_BACKUP_BUCKET": "school-private-backup-fixture",
    "SCHOOL_BACKUP_KMS_ARN": KMS,
    "SCHOOL_BACKUP_RESTORE_ISOLATED": "true",
    "SCHOOL_BACKUP_ALERTS_ENABLED": "true",
}


class RecoveryTests(TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, CONFIG, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.reference = timezone.localtime().date()
        self.client = Mock()
        self.make_dump = Mock(side_effect=lambda p: p.write_bytes(DATA))
        self.factory = Mock(return_value=self.client)
        self.metadata = {
            "Metadata": {"sha256": HASH, "backup-date": self.reference.isoformat()},
            "VersionId": "revision-A",
            "ContentLength": len(DATA),
            "ServerSideEncryption": "aws:kms",
            "SSEKMSKeyId": KMS,
            "ObjectLockMode": "GOVERNANCE",
            "ObjectLockRetainUntilDate": timezone.now() + timedelta(days=35),
        }
        self.client.put_object.return_value = {"VersionId": "revision-A"}
        self.client.head_object.return_value = self.metadata

    def test_encrypted_checksum_version_and_one_export_per_sast_date(self):
        self.assertTrue(
            nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        )
        self.assertFalse(
            nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        )
        self.make_dump.assert_called_once()
        request = self.client.put_object.call_args.kwargs
        self.assertEqual(request["ServerSideEncryption"], "aws:kms")
        self.assertEqual(request["SSEKMSKeyId"], KMS)
        self.assertEqual(request["ExpectedBucketOwner"], "444455556666")
        self.assertEqual(request["IfNoneMatch"], "*")
        self.assertEqual(request["ChecksumAlgorithm"], "SHA256")
        self.assertEqual(
            request["ChecksumSHA256"], base64.b64encode(bytes.fromhex(HASH)).decode()
        )
        record = BackupLog.objects.get()
        self.assertEqual(record.local_date, self.reference)
        self.assertEqual(record.sha256, HASH)
        self.assertEqual(record.version, "revision-A")
        self.assertEqual(record.status, BackupLog.Status.SUCCEEDED)

    def test_object_is_recovered_after_duplicate_precondition_without_new_version(self):
        self.client.put_object.side_effect = ClientError(
            {"ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject"
        )
        self.assertTrue(
            nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        )
        self.assertNotIn("VersionId", self.client.head_object.call_args.kwargs)
        self.assertEqual(BackupLog.objects.get().sha256, HASH)

    def test_failure_alert_no_raw_subprocess_details(self):
        user = get_user_model()
        user.objects.create_superuser(
            "recovery", "recovery@example.test", "fixture-password-only"
        )
        user.objects.create_user("not-super", "ordinary@example.test", is_staff=True)
        self.make_dump.side_effect = RuntimeError("secret-leak-fixture")
        with self.assertRaisesMessage(BackupError, "backup_operation_failed"):
            nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        self.client.put_object.assert_not_called()
        self.assertEqual(BackupLog.objects.get().status, BackupLog.Status.FAILED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["recovery@example.test"])
        self.assertTrue("secret-leak-fixture" not in mail.outbox[0].body)

    def test_controls_fail_before_export_for_same_account_and_disabled_settings(self):
        with (
            patch.dict(
                os.environ,
                {"SCHOOL_BACKUP_ACCOUNT": CONFIG["SCHOOL_BACKUP_SOURCE_ACCOUNT"]},
            ),
            self.assertRaisesMessage(BackupError, "backup_requires_separate_account"),
        ):
            nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        with (
            patch.dict(os.environ, {"SCHOOL_BACKUPS_ENABLED": "false"}),
            self.assertRaisesMessage(BackupError, "backup_not_approved"),
        ):
            nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        with (
            patch.dict(os.environ, {"AWS_REGION": "eu-north-1"}),
            self.assertRaisesMessage(BackupError, "wrong_backup_task_region"),
        ):
            nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        self.factory.assert_not_called()
        self.make_dump.assert_not_called()
        self.assertFalse(BackupLog.objects.exists())

    def test_dump_rejects_unverified_connection(self):
        with self.assertRaisesMessage(BackupError, "unverified_postgresql_source"):
            pg_env()

    def test_version_and_object_lock_mismatch_cannot_pass(self):
        self.metadata["ObjectLockMode"] = "COMPLIANCE"
        with self.assertRaisesMessage(BackupError, "backup_object_controls_unverified"):
            nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        self.assertEqual(BackupLog.objects.get().status, BackupLog.Status.FAILED)

    def test_restore_checks_pinned_object_and_records_rehearsal(self):
        nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        self.client.get_object.return_value = {
            **self.metadata,
            "Body": io.BytesIO(DATA),
        }
        cluster = Mock(
            side_effect=lambda path, *, work: self.assertEqual(path.read_bytes(), DATA)
        )
        self.assertTrue(rehearsed_restore(client_factory=self.factory, cluster=cluster))
        cluster.assert_called_once()
        self.assertEqual(
            self.client.get_object.call_args.kwargs["VersionId"], "revision-A"
        )
        self.assertEqual(BackupLog.objects.get(operation="RESTORE").sha256, HASH)

    def test_restore_refuses_modified_archive_before_launching_cluster(self):
        nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        self.client.get_object.return_value = {
            **self.metadata,
            "Body": io.BytesIO(b"x" * len(DATA)),
        }
        cluster = Mock()
        with self.assertRaisesMessage(BackupError, "backup_restore_checksum_mismatch"):
            rehearsed_restore(client_factory=self.factory, cluster=cluster)
        cluster.assert_not_called()
        self.assertEqual(
            BackupLog.objects.get(operation="RESTORE").status, BackupLog.Status.FAILED
        )

    def test_restore_rejects_unverified_path_and_isolation_flag(self):
        nightly_backup(client_factory=self.factory, make_dump=self.make_dump)
        row = BackupLog.objects.get()
        row.object_key = "reports/synthetic.csv"
        with (
            tempfile.TemporaryDirectory() as work,
            self.assertRaisesMessage(BackupError, "unverified_backup_record"),
        ):
            fetch_trusted_dump(
                Path(work) / "bad", row, client=self.client, target=Target.checked()
            )
        self.client.get_object.assert_not_called()
        with (
            patch.dict(os.environ, {"SCHOOL_BACKUP_RESTORE_ISOLATED": "false"}),
            self.assertRaisesMessage(BackupError, "restore_environment_not_approved"),
        ):
            rehearsed_restore(client_factory=self.factory)
        self.assertFalse(BackupLog.objects.filter(operation="RESTORE").exists())


@skipUnless(
    os.getenv("SCHOOL_BACKUP_RUN_PG_REHEARSAL") == "1",
    "Requires disposable PostgreSQL binaries and Unix sockets.",
)
class ActualPostgresRehearsalTests(TestCase):
    def test_native_dump_restores_to_fresh_private_socket_and_leaves_source_unchanged(
        self,
    ):
        with tempfile.TemporaryDirectory(prefix="school-fixture-") as tmp:
            work = Path(tmp)
            data = work / "source"
            sock = work / "sock"
            sock.mkdir(mode=0o700)
            destination = work / "destination"
            destination.mkdir(mode=0o700)
            env = {
                **child_environment(),
                "PGHOST": str(sock),
                "PGPORT": "5432",
                "PGSSLMODE": "disable",
            }
            run(
                [
                    "initdb",
                    "-D",
                    str(data),
                    "-U",
                    "fixture_owner",
                    "--auth-local=trust",
                    "--no-locale",
                ],
                environment=env,
                timeout=70,
                code="fixture_initdb_failed",
            )
            with (data / "postgresql.conf").open("a", encoding="utf-8") as config:
                config.write(
                    f"\nlisten_addresses = ''\nunix_socket_directories = '{sock}'\nunix_socket_permissions = 0700\n"
                )
            try:
                run(
                    [
                        "pg_ctl",
                        "-D",
                        str(data),
                        "--wait",
                        "-l",
                        str(work / "source.log"),
                        "start",
                    ],
                    environment=env,
                    timeout=80,
                    code="fixture_postgres_start_failed",
                )
                psql = [
                    "psql",
                    "-X",
                    "-w",
                    "-U",
                    "fixture_owner",
                    "-d",
                    "postgres",
                    "-v",
                    "ON_ERROR_STOP=1",
                ]
                sql = (
                    "CREATE TABLE django_migrations(id integer); CREATE TABLE school_portal_institution(id integer); "
                    "CREATE TABLE school_portal_learnerenrollment(id integer); "
                    "INSERT INTO school_portal_learnerenrollment VALUES (12345);"
                )
                run(
                    psql + ["-c", sql],
                    environment=env,
                    timeout=15,
                    code="fixture_table_create_failed",
                )
                archive = work / "synthetic.dump"
                run(
                    [
                        "pg_dump",
                        "-w",
                        "-U",
                        "fixture_owner",
                        "-d",
                        "postgres",
                        "--format=custom",
                        "-f",
                        str(archive),
                    ],
                    environment=env,
                    timeout=35,
                    code="fixture_dump_failed",
                )
                self.assertGreater(digest(archive)[1], 0)
                with patch(
                    "school_backups.restore.CHECK_SCHEMA",
                    CHECK_SCHEMA.rstrip()
                    + " AND (SELECT id FROM school_portal_learnerenrollment) = 12345",
                ):
                    local_test_cluster(archive, work=destination)
                self.assertFalse((destination / "pgdata" / "postmaster.pid").exists())
                run(
                    psql
                    + [
                        "-c",
                        "SELECT id FROM school_portal_learnerenrollment WHERE id = 12345",
                    ],
                    environment=env,
                    timeout=15,
                    code="fixture_source_recheck_failed",
                )
            finally:
                if (data / "postmaster.pid").exists():
                    run(
                        [
                            "pg_ctl",
                            "-D",
                            str(data),
                            "--wait",
                            "--mode",
                            "immediate",
                            "stop",
                        ],
                        environment=env,
                        timeout=45,
                        code="fixture_cleanup_failed",
                    )
