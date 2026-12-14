# School database backups: deployment and recovery runbook

**Prepared only.** Stockholm staging is unchanged. Never copy Stockholm data
into the Cape Town backup setup. Do not switch on these controls until the
owner has approved an AWS source account and distinct backup account, a
verified Cape Town database, network path, budget, and a data-location and
retention review covering the database, application, uploads, reports, logs,
mail and backups. This infrastructure does not establish a legal compliance
determination.

## Setup

1. Add `school_backups` to Django `INSTALLED_APPS`, review the pending migrations
   and apply them on the intended application database. The backup and restore
   task images must contain a compatible PostgreSQL client; the restore image
   also needs `initdb`, `pg_ctl` and the PostgreSQL server binaries on the app's
   PostgreSQL binary path. Use a non-root task and encrypted ephemeral storage
   sized for the dump or expanded restore. Runtime commands suppress native
   subprocess output; do not turn on shell tracing.
2. Review `deploy/ecs/school-cape-town-backup-destination.yml` in an approved,
   separate backup account in `af-south-1`. Assign separate writer, restore and
   S3 replication roles from the approved source account; ensure both account's
   resource policies and source identity policies authorize only the documented
   methods. The writer can PUT and read object headers, but is not granted
   `kms:Decrypt`; the restore role can read only versioned dump objects and
   decrypt in S3. Neither can delete object versions or bypass governance.
   Do not attach broad S3/KMS identity policies to either role.
3. Connect versioned uploads and report buckets **in Cape Town only** to the
   backup destination with S3 Replication rules `school-uploads/` and
   `reports/`. Use Enabled on SourceSelectionCriteria → SseKmsEncryptedObjects,
   destination owner account and destination KMS key ARN, and Disabled delete
   marker replication for each filtered rule. Use bucket owner enforced on the
   destination. The source replication role must trust `s3.amazonaws.com`;
   limit `s3:GetReplicationConfiguration` and listing to the source bucket and
   grant `s3:GetObjectVersionForReplication`, `s3:GetObjectVersionAcl`,
   `s3:GetObjectVersionTagging`, `s3:GetObjectRetention` and
   `s3:GetObjectLegalHold` only on the two source prefixes. Grant source-KMS
   decrypt via S3 Cape Town only for those prefixes and destination grants only
   for the matching prefixes. Set the source role's destination identity policy
   to `s3:ReplicateObject` and `s3:ReplicateTags` restricted to those keys.
   Validate destination-owned encrypted replicas and their retention in a
   synthetic test. Existing objects are not retroactively replicated by a new
   rule; any Batch Replication needs separate approval and cost review.
4. Create two ECS task definitions: nightly takes
   `python manage.py run_school_database_backup`; quarterly takes
   `python manage.py restore_school_database_test --latest --confirm-disposable`.
   Use different roles, connection access and security groups. Scheduler trust
   should be `scheduler.amazonaws.com` scoped to the approved source account
   and schedule group. Restrict its permissions to `ecs:RunTask` for the two
   exact task revisions in the intended Cape Town cluster and `iam:PassRole`
   for those specific task and execution roles to ECS only. Disable public IP,
   ECS Exec and outbound access other than approved audit database, S3/STS
   endpoints and notification SMTP. The restore process receives *no* live
   PostgreSQL connection parameters and uses a Unix socket in a fresh private
   directory. There is no operator-supplied target connection URL.
5. Review the disabled `deploy/ecs/school-cape-town-backup-schedules.yml`:
   nightly 02:00 SAST and quarterly Jan/Apr/Jul/Oct day one 04:00 SAST. Keep
   disabled until synthetic verification of real ECS task completion, correct
   object version/SSE-KMS/lock/metadata, SMTP and an actual disposable restore.
   Scheduler retries the ECS API invocation, not the task exit; add an ECS
   stopped-task alarm plus a dead-letter destination, and investigate nonzero
   exits or absent successful BackupLog entries.

## Variables and choices

| Variable | Default / purpose |
|---|---|
| `AWS_REGION` | Must be exactly `af-south-1`; if present `AWS_DEFAULT_REGION` must match. |
| `SCHOOL_BACKUPS_ENABLED` | Off; no cloud access before explicit enablement. |
| `SCHOOL_BACKUP_RESIDENCY_ATTESTED` | Off; operator must verify the source data region and policy. The flag does not verify the database region. |
| `SCHOOL_BACKUP_SOURCE_ACCOUNT`, `SCHOOL_BACKUP_ACCOUNT` | Distinct explicit 12-digit account IDs. Actual STS and bucket owner must match. |
| `SCHOOL_BACKUP_BUCKET`, `SCHOOL_BACKUP_KMS_ARN` | Approved private versioned locked bucket and dedicated Cape Town backup-account key. |
| `BACKUP_RETENTION_DAYS` | 35; range 35–365. Must equal bucket governance/default and lifecycle policy. |
| `SCHOOL_BACKUP_DB_ALIAS` | Default `default`; PostgreSQL source alias. The normal Django connection records audit events. |
| `SCHOOL_BACKUP_DB_EXPECTED_HOST`, `SCHOOL_BACKUP_DB_EXPECTED_NAME` | Pin the exact approved source endpoint and database. |
| `SCHOOL_BACKUP_PG_BIN_DIR` | Optional absolute directory of reviewed PostgreSQL binaries, prepended to the subprocess PATH. |
| `SCHOOL_BACKUP_DB_CA_FILE` | Absolute trusted CA file; verify-full, no TLS downgrade. |
| `SCHOOL_BACKUP_PGDUMP_USER`, `SCHOOL_BACKUP_PGDUMP_PASSWORD` | ECS secret references for a dedicated read-only dump login. It must have the least permissions that can dump protected school tables; test RLS/ownership compatibility. Never log or save the values. |
| `SCHOOL_BACKUP_RESTORE_ISOLATED` | Off; enable only in the isolated restore task. |
| `SCHOOL_BACKUP_ALERTS_ENABLED`, `SCHOOL_BACKUP_ALERT_EMAILS` | SMTP off by default; optional comma-separated filter narrowing active superusers, no personal data or attachments. |

The archive is PostgreSQL custom format. Its bytes are SHA-256 checksummed,
sent by HTTPS and encrypted by SSE-KMS in S3. The private local archive
exists in task scratch only (deployment must provide encryption at rest there).
A single conditional PUT caps each dump at 5 GB; larger archives fail closed
until an approved multipart design exists. No remote object overwrites or
delete permission; the verified version and checksum are stored in BackupLog.
Governance protection sets the minimum retention. Lifecycle moves eligible
dumps at 30 days and marks aged versions for expiry; AWS lifecycle is
asynchronous and locks may extend removal. Monitor actual noncurrent-version
deletion and replication lag. Do not promise immediate physical deletion or
legal sign-off based on lifecycle settings alone. Live privacy erasure is a
separate workflow from backup retention. Storage transitions and retrievals
incur charges and must be reviewed before provisioning.

## Restore rehearsal

Run `python manage.py restore_school_database_test --date YYYY-MM-DD --confirm-disposable`
from the isolated drill environment, or use `--latest`. Select only a confirmed
BackupLog and fetch the recorded version from the expected account and key.
The program checks encryption, object lock, metadata, size and hash before
starting PostgreSQL. It restores with a non-superuser into a **new** disposable
database, verifies representative school tables, stops the cluster and removes
its private temporary files. Check Django Admin → School database recovery →
Backup logs for the result. Do not try arbitrary uploaded dumps or reuse this
task for live recovery. Supabase-managed extensions, roles, Auth and objects
outside the database may require a broader independently tested disaster
recovery procedure; no coverage is claimed. Isolated rehearsal failure is a
release blocker, not permission to weaken the safety checks.

References: [PostgreSQL pg_restore](https://www.postgresql.org/docs/18/app-pgrestore.html),
[AWS Object Lock and replication](https://docs.aws.amazon.com/us_en/AmazonS3/latest/userguide/object-lock-managing.html),
[AWS Scheduler ECS tasks](https://docs.aws.amazon.com/scheduler/latest/UserGuide/ecs-task-scheduler.html).

### Synthetic tests

Run `python -m django test school_backups --settings=school_backups.test_settings`
from the backend directory. Add `SCHOOL_BACKUP_RUN_PG_REHEARSAL=1` and
`SCHOOL_BACKUP_PG_BIN_DIR=/absolute/path/to/postgresql/bin` for the optional
native PostgreSQL dump/restore integration test. Run that test only in a
fixture environment with local Unix sockets enabled; it creates exactly two
temporary clusters and never uses an existing database.
