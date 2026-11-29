# AWS recovery copy for Supabase Storage

Supabase Storage is the application's write destination. An AWS Lambda job
reads the three Supabase file buckets every hour and copies files into a
private, encrypted and versioned AWS S3 bucket. Each source key is preserved
under its role folder. A completed scan records exact version IDs and SHA-256
checksums in `manifests/current.json`.

| AWS S3 folder | Staging Supabase bucket | Production Supabase bucket |
| --- | --- | --- |
| `students/` | `amaris-staging-students` | `Amaris Mathematics Academy` |
| `tutors/` | `amaris-tutor-files` | `amaris-tutor-files` |
| `django-admin/` | `amaris-staging-admin` | `amaris-cms-files` |

The staging installation is `amaris-staging-storage-mirror` in `eu-north-1`.
The guarded staging workflow verifies privacy and versioning, restores every
listed file to the runner's memory for hash verification, and checks that a
repeat scan creates no additional file versions before enabling the schedule.
The test never publishes file content or keys to logs.

The S3 object versions and manifest are the recovery point for files. For a
restore, select an eligible manifest version, download each indicated AWS
object version, verify its checksum and byte count, and upload it to its
original bucket and key using the Supabase Storage API. Test a restore in an
isolated project before switching any application configuration. Production
needs its own credentials, bucket, region decision and retention policy.
PostgreSQL and Supabase Auth remain separate recovery jobs.

When a source file is removed, the next complete manifest excludes it and
older AWS versions remain recoverable. Retain those versions only for the
applicable retention period. Production rollout must set a retention and
erasure process for both copies. An incomplete scan retains the previous
manifest. Check Lambda invocation errors and the last successful scan before
using the recovery point. The current Lambda handles files up to 480 MiB;
larger files fail visibly and require a larger copy job. AWS- or Vimeo-hosted
lesson videos are outside this Supabase file mirror.

Keep the source credentials in encrypted SSM Parameter Store. The Lambda
role can read its own parameter and write only to the dedicated S3 bucket.
Supabase S3 credentials are project-wide, so keep the staging and production
credentials separate and rotate the mirror parameter when a key changes.
