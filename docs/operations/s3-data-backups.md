# Website data in private AWS S3

| Data | How it reaches S3 | How often | Kept for |
|---|---|---|---|
| Staging database (AWS RDS), and the staging and live databases (Supabase) | Workflow **Database backup to S3** | Every day, planned for 03:23 South African time | 35 days; the copy from the 1st of each month for 400 days |
| Files in Supabase storage | Lambdas `amaris-staging-storage-mirror` and `amaris-production-storage-mirror` | Every hour | See the mirror buckets |
| Course media, announcements, homework, tutor personnel files | Written straight to S3 by the website | At upload | Until removed |

S3 holds copies of the databases; it cannot run one. Since 23 December 2026 the staging website uses RDS, so its backup is
the `staging-rds` file. The `staging` file is still needed for sign-in accounts (`auth`) and the assistant's history
(`amaris_assistant`), which stay in Supabase. The `staging-rds` backup reaches RDS through a staging server, so it is
skipped while staging is switched off. RDS also keeps its own backups for 7 days.

Backups are in `amaris-staging-db-recovery-<account>-eu-north-1` and `amaris-production-db-recovery-<account>-eu-north-1`,
under `daily/` and `monthly/`. Both buckets are private, encrypted at rest and versioned. Clean-up rules cover only those two folders.

Each run downloads its own backup from S3, restores it into a throwaway database with no network, and compares the row
count of every table. Only backups that pass get the tag `restore-tested=yes`. If a run fails, it emails the AWS alarm address.
A run fails if the database login can no longer read a required part, such as the sign-in accounts (`auth` schema). On the
live Supabase project the login `amaris_backup_ro` reads through `pg_read_all_data`, granted `with inherit true`.

The monthly encrypted GitHub backup in [monthly-production-backups.md](monthly-production-backups.md) is separate and still runs.

## Restore

1. Stop changes to the website, and keep the damaged database.
2. In the S3 bucket, choose the newest backup from before the problem that has the tag `restore-tested=yes`, and download it.
3. Create a **new** Supabase project with PostgreSQL 17. Never restore over the live database.
4. Restore the application tables. Every new project already has its own `public` and `auth` schemas, so load the
   sign-in rows first if the backup includes them:

   ```bash
   pg_restore --data-only --no-owner --no-privileges --schema=auth --table=users --table=identities -d "$NEW_DATABASE_URL" backup.dump
   pg_restore --list backup.dump | grep -v ' SCHEMA - public' > contents
   pg_restore --use-list=contents --schema=public --exit-on-error --no-owner --no-privileges -d "$NEW_DATABASE_URL" backup.dump
   ```

5. The backup leaves out database permissions. Check the row-level security rules and grants before connecting the website.
6. Compare payments with PayFast for anything paid after the backup, then point the website at the new database.

The nightly check proves that the backup loads into plain PostgreSQL 17. Steps 3 to 5 have not been rehearsed on a new Supabase project.

## Run it by hand

Open **Actions → Database backup to S3 → Run workflow** on `main`. To create or check the buckets, run
`python scripts/backup/database_to_s3.py setup` with AWS administrator access.

GitHub can start scheduled runs hours late or miss them, so the workflow has four start times a day and skips databases
already backed up that day. The failure email is sent by the run itself, so a run that never starts sends nothing.
