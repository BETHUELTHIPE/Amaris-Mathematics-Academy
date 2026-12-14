# School weekly activity reports

- Friday 07:00 Africa/Johannesburg uses one Celery Beat schedule on queue `school_reports`.
  The report period is the preceding Friday 00:00 inclusive to this Friday 00:00 exclusive, local time.
  The admin manual run accepts an explicit, completed Friday; it shows the email warning.
- Deploy migration 0011 before activating a report worker or the admin screens. Import
  `ReportRun` and `ReportNotificationLog` in app models, register `reports_admin`, and
  import `report_tasks` so the named Celery task is discoverable. Run a worker on the
  dedicated report queue and one scheduler, no new production schedule by default.
- Leave `SCHOOLS_REPORTS_ENABLED` and `SCHOOLS_REPORTS_EMAIL_ENABLED` false until the
  database, runtime, and bucket are approved. `SCHOOLS_REPORTS_SYNTHETIC_ONLY` defaults
  true and requires staging. Records are filtered to reserved test contacts and rendered
  with test names. An InMemoryStorage alias is only usable for fixture generation with
  `SCHOOLS_REPORTS_ALLOW_TEST_STORAGE` enabled; it is never accepted for admin download.
- Real data requires `SCHOOLS_REPORTS_REGION=af-south-1`, `AWS_REGION=af-south-1`,
  `SCHOOLS_ACTIVITY_DATA_REGION=af-south-1` and a separately verified
  `SCHOOLS_REPORTS_RESIDENCY_VERIFIED`. This assertion is not proof by itself:
  verify runtime, database and replicas, storage, backups, execution/monitoring,
  data-flow legal basis, retention and deletion procedures before enabling it. School
  learner rows are rechecked for institution approval and minor consent at report time.
- Configure the `school_reports` S3 alias with regional HTTPS, SigV4, no public
  ACL, no custom domain or location prefix, the report SSE-KMS key, and
  `file_overwrite=True`. Block public access and use versioning. The worker role
  needs scoped read/write on `reports/*`, appropriate KMS access and
  `s3:GetBucketLocation`; no delete. Use short-lived ECS role credentials only.
  Lock in compatible publication/retention controls before processing learner names.
- One manifest per week marks all three workbooks available together. A failed
  write may leave encrypted partial files privately in S3; the manifest stays
  unavailable, retries replace only their own pending keys, and no success
  emails are sent until every file and checksum has been stored. Uncertain
  provider outcomes are never resent automatically.
- `SCHOOLS_REPORTS_RECIPIENTS` optionally limits active superusers to an explicit
  list. Synthetic email only permits `example.test` via local SMTP/test backend.
  `SCHOOLS_REPORTS_ADMIN_ORIGIN` is an approved HTTPS origin. Emails contain only
  role/week aggregates and an authenticated admin link, not files, signed URLs
  or learner identities. The issuance of a five-minute download is auditable;
  the audit is not a claim the recipient fetched the file.
- Use `python manage.py queue_school_weekly_report --friday YYYY-MM-DD` to
  request a completed week. Repeated successful-week requests never overwrite
  files or send duplicate notices. Retry starts at 60, 120 and 240 seconds.
  Resolve known failed or uncertain notification rows with operator review;
  a stable SMTP connection accepting a message does not prove inbox placement.
