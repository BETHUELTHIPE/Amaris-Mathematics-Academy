# Amaris school and college onboarding (staging candidate)

## What is in this candidate

- Independent Django app, migrations and seeded CAPS/IEB Grade R–12, TVET NC(V) Levels 2–4,
  CET Grade 12 and configurable CET Level 4. All nine provinces. Pricing starts at
  R450 per learner per month and 12 months per invoice.
- School registration, private email verification, separate Amaris approval of school
  authority, school-scoped dashboard, original CSV template, and school-admin upload
  route. School-admin operations require a verified TOTP session and Django permissions.
- Private originals and converted XLSX CSV under the UUID upload prefix. Bounded inputs,
  per-row/type errors, checksums, guardian attestation, preview without creating learners,
  and idempotent Celery confirmation. Database writes commit all-or-nothing. On a failure,
  the private audit file is retained when storage succeeded, but no learners are created.
- Sponsor links are signed, expire after seven days and expose only school name, invoice
  reference, learner count, amount and payment status. Copy/share links only with intended
  sponsors. No school contact details or learner data are in the projection.
- Invoice snapshots, manual EFT/PO review, and a PayFast **Sandbox-only** checkout and
  independent ITN verification path. Positive, matching ZAR amounts and idempotent receipts
  are mandatory. A checkout return never confirms payment.
- Disabled-by-default upload emails via Django's existing email backend. Configure SES SMTP
  for this integration and use stage-only recipients. Attempts are audited. Known failures
  are retryable; delivery exceptions with an uncertain provider result are held for review.

## Decisions and release gates

- Use the project's Celery/Redis, with dedicated queue `school_uploads`; enqueue only a job
  UUID. Worker redeliveries are harmless after a committed result. Queue submission failure
  keeps a confirmed job retryable.
- Ministries/campuses may assign different registration IDs. The candidate preserves
  leading zeros and accepts 5–16 numeric digits; verify the institution's authority before
  approval. Approval is separate from inbox ownership and prevents a verified impostor from
  collecting learner data for a school.
- The staging learner workspace issues one-time setup links after a successful confirmed
  upload when both invite and email flags are on. Tokens are random (256 bits), stored
  only as hashes, expire after 24 hours by default, and are consumed by a CSRF-protected
  POST. The URL fragment is not sent in GET requests or HTTP referrers; email scanners
  cannot use the link merely by opening it. Reissue revokes older links and is rate limited.
  Automatic delivery does not repeat an ambiguous send. No password is emailed.
- Each learner has a different opaque username. Email-less minors use the approved
  guardian recipient for setup, with separate links and distinct usernames for siblings.
  Adult first-time setup records the accepted draft learner terms version and timestamp.
  The current template requires policy review before use with real learners.
- This is a separate school learner session, not an implicit link to Supabase or any
  existing profile. Learner credentials are intentionally inactive in the generic Django
  backend; the dedicated scoped backend authenticates them only through the learner
  sign-in flow. Do not change those accounts to active in standard Django Admin.
- A verified settlement activates the exact learner seats on the invoice snapshot inside
  the school workspace. Adding learners later never silently adds them to a previously
  paid invoice or locks out the covered cohort. Sign-in requires unexpired verified
  coverage by default; the disabled-gate option permits the pilot account page only.
  Reissue any provisional quotes created before seat snapshots were added.
- Still separate: verified identity handoff into Amaris’s existing Supabase sign-in,
  course/video entitlements, and policy for paid school seats across those services.
  This candidate does not unlock an existing Amaris paid service or create a Supabase
  account. No real learner email or settlement should be used for pilot acceptance.
- Use an approved guardian attestation and record its actor, version and timestamp. Have
  Amaris confirm the consent evidence, retention and withdrawal process and take legal
  advice when needed. POPIA children’s information provisions are in sections 34 and 35:
  https://www.justice.gov.za/legislation/acts/2013-004.pdf.
- Django model tables are not intended for Supabase's public data API. Enforce RLS, revoke
  public API role grants, and verify that the intended Django role owns/has specifically
  authorized access. Do not bypass RLS. Keep real learner/guardian details out of staging.
- CSV/XLSX conversion keeps the data unchanged for validation, with formula cells rejected.
  Keep original downloads admin-only; treat files as untrusted and do not open spreadsheet
  originals with macros or external content enabled. Schools re-upload corrected files
  instead of editing confirmed records.
- Documented next gates: real PostgreSQL + ECS browser onboarding, SES sandbox and broker
  retries, private KMS storage/5-minute presign, genuine PayFast Sandbox payment delivery,
  application-wide learner entitlement integration, formal receipt format, and lifecycle
  review. The code does not switch on any production provider or modify AWS.

## Setup on AWS ECS staging

1. Apply `python manage.py migrate` to a staging-only database with a reviewed migration
   role. Run `python manage.py check` and `python manage.py test school_portal`. Run the
   former on the web and worker images. Both services use the same image and staging DB.
2. Provision a **private** eu-north-1 bucket dedicated to school uploads, block
   every form of public access, enable versioning and default SSE-KMS, and enforce HTTPS/SSE-KMS.
   Allow the task role only `s3:PutObject` and `s3:GetObject` on
   `school-uploads/schools/*` (no DeleteObject); grant the necessary use of the single
   KMS key to the corresponding role and key policy. Do not grant public reads and do not
   reuse production credentials. Restrict access to records and verify region/processing terms.
3. School endpoints: `/schools/register/`, `/schools/login/`. Enrol staff in Django OTP
   TOTP devices and verify staff at `/schools/staff/verify/` before accessing school admin.
   Assign model permissions narrowly. Make sure the ECS gateway applies HTTPS, static assets,
   request size limits and shared Redis rate-limit storage. Only configure explicitly trusted
   PayFast proxies that append their observed socket peer; never trust arbitrary XFF.
4. Keep web and worker services separate. Web uses the existing gunicorn entry point; worker
   uses `celery -A amaris_cms worker -Q school_uploads --loglevel=INFO` (without a task result
   backend output). Route no unrelated jobs to that queue. Do not pause existing Amaris services.
5. Use the existing Django mail settings with Amazon SES via its verified SMTP endpoint.
   Set a verified sender and synthetic staging recipients. Create the Django group
   `Upload alerts` with only authorized active staff. Retry known failures using
   `python manage.py retry_school_upload_notices`; manually reconcile ambiguous delivery attempts.
6. Verify private presigns (including 403 for unsigned access) and KMS policy before
   toggling the portal on. `UPLOAD_RETENTION_DAYS` is documentation/config only; if Amaris
   approves deletion, apply a bucket lifecycle rule for the uploads prefix, separately
   deciding how to age noncurrent versions and preserve audit holds.

| Environment setting | Purpose |
|---|---|
| `SCHOOLS_PORTAL_ENABLED` | Default false. Gates school web, admin, notification and worker routes. |
| `SCHOOLS_DEPLOYMENT_ENV` | Must explicitly equal `staging` for sandbox checkout. |
| `SCHOOLS_PORTAL_ORIGIN` | Verified staging HTTPS origin for links. No path or query. |
| `SCHOOLS_PORTAL_EMAIL_ENABLED` | Default false. Enables verification and upload mail. |
| `SCHOOLS_SETUP_LINKS_ENABLED` | Default false. Enables one-time setup in the staging learner portal. |
| `SCHOOLS_SETUP_LINK_HOURS` | Default 24; clamped to 1–72 hours. |
| `SCHOOLS_LEARNER_PAYMENT_GATE` | Default true. Only learners on a current settled seat can sign in. |
| `SCHOOLS_UPLOAD_BUCKET`, `SCHOOLS_UPLOAD_KMS_KEY` | Both required; no local file fallback. |
| `UPLOAD_RETENTION_DAYS` | Optional policy; default no automatic deletion. |
| `SCHOOLS_PAYFAST_SANDBOX_ENABLED` | Default false; cannot enable a live merchant. |
| `SCHOOLS_PAYFAST_SANDBOX_MERCHANT_ID`, `…_MERCHANT_KEY`, `…_PASSPHRASE` | Sandbox secrets from managed environment only. |
| `SCHOOLS_PAYFAST_SANDBOX_SOURCES`, `SCHOOLS_PAYFAST_TRUSTED_PROXIES` | Verified CIDRs as comma-separated values; empty is fail-closed for ITNs. |
| Existing `DATABASE_URL`, `DJANGO_SECRET_KEY`, `CELERY_BROKER_URL` and Django email environment | Use staging-only values and restricted runtime roles. |

For the disposable Chromium test, install the stated Playwright test dependency
(`playwright==1.56.0`) and a working Chromium binary, then run
`RUN_SCHOOL_BROWSER_QA=1 SCHOOL_BROWSER_PATH=/path/to/chromium python manage.py test school_portal.test_learner_browser`
from the backend folder. This never calls an external mail or payment provider.
Keep click-tracking URL rewriting disabled on learner setup email. The setup page uses
same-origin referrers for Django CSRF; the fragment remains absent from every HTTP request.

## Institution directory and verified claims

Sector and exam body are independent. Grade levels and pricing are keyed by exam body.
Public IEB requests are flagged rather than refused. An independent school is not marked
IEB based on its sector or on the DBE exam-centre number. The importer preserves
previous admin-verified IEB decisions. The old draft school rows retain their primary keys
and relationships, but staff must re-verify their classification before uploads resume.
Review Django's institution model permissions after the rename.

Use `/schools/directory/?q=...` (three characters minimum, at most 20 names). PostgreSQL's
`pg_trgm` extension and GIN indexes support typo matching. The migration role must be
allowed to install the extension. The production-shaped endpoint returns only an opaque
selection key and display fields; there are no personal contacts in the directory. Use
the same picker on registration and from Django Admin → Institutions → Find institution
for learner upload. A parent TVET college is searchable, but only a verified campus with
an official provider code can be claimed and used for uploads.

The staff claim-review screen requires the supplied email already to be verified. Staff
must independently verify the primary claimant’s authority and the exam body. One
institution has one verified primary claimant, and one user may be primary for only one
identifier. Other verified applicants remain inactive until that primary claimant
approves them. Unlisted claims stay private; an alert is sent to authorized staging
staff when mail is enabled. Staff must link a verified official entry or record an authoritative identifier and
evidence URL before making an unlisted institution eligible. Manual TVET reviews must
also link the official parent college. The scheme does not invent official identifiers.

### Reproducible official imports

Run these against an isolated or approved staging database only. The command defaults
to a dry run. Compare its counts against the release inventory below before adding
`--apply`. It upserts by immutable source key and prints rows missing from a later
snapshot; those rows are marked absent, not deleted. No files containing staff contacts
are committed to the repository.

- **DBE schools**: [official EMIS downloads](https://www.education.gov.za/EMIS/EMISDownloads/tabid/466/Default.aspx);
  the pinned Q3 2025 *National* XLSX has 25,527 EMIS rows (22,779 public, 2,748 independent).
  Run `python manage.py import_institution_directory DBE path/to/national.xlsx`. Literal
  `99` means an absent location and remains blank rather than guessed. Only the public
  listing projection and operational status are imported, not principal details or contacts.
- **Public TVET colleges**: [DHET current public roster](https://www.dhet.gov.za/regionaloffices/educational-institutions/technical-vocational-education-and-training-colleges-tvet-colleges.html)
  joined to [DHET TVETMIS register](https://dhetwebapps.dhet.gov.za/TECHNICA%20Documents/TVETMISProviderCodeList20230324.pdf).
  Run `python manage.py import_institution_directory DHET-TVET path/to/roster.html --provider-register path/to/codes.pdf`.
  All 50 college identities reconcile, including Coastal KwaZulu-Natal provider 506.
  The 2023 register's 289 child codes do not prove current campus coverage. The DHET master
  workbook could not be retrieved in this session. No campus rows are promoted from it or
  from the historical HTML campus list. Service staff can run `DHET-CAMPUS` later with a
  reconciled current official structured export (headers: provider_code, parent_provider_code,
  name, town, province, status), provider register, download SHA-256, official publication URL,
  and reviewed publication date. Claimable campus status must be OPEN or ACTIVE.
- **Public CET colleges**: [Government Gazette 53766, Notice 6895](https://www.gov.za/sites/default/files/gcis_document/202512/53766gon6895.pdf)
  identifies all nine institutions. Run `python manage.py import_institution_directory DHET-CET path/to/gazette.pdf`.
  The notice does not supply college-level EMIS identifiers or towns. It does not make
  CET college rows self-claimable; community learning centre IDs cannot stand in for college IDs.
  The official reference workbook required authentication. `CET Level 4` stays configurable.
- **IEB**: no client-school list was supplied. Independent DBE schools remain searchable.
  `IEB` imports an audited export containing a NatEmis column and a verified IEB publication
  URL and SHA-256; unmatched identifiers block the update, and former members are flagged
  for review rather than silently reclassified.

The PDF-based import commands require `pdftotext` from Poppler in the one-time importer
environment. It is not needed by ECS web or Celery. The existing learner CSV/XLSX intake,
guardian attestation, transactional Celery confirmation, and one-time learner links are
preserved. Do not deploy or use real learner data until the directory/claim and actual
storage, email and worker workflows pass staging.

## ECS staging release gate

Build the ARM64 candidate from the verified running staging backend, preserving its unrelated
applications, settings and routes. `deploy/ecs/Dockerfile.school-staging-candidate` is an
additive overlay; it leaves the portal disabled by default. The Actions image workflow may
publish a scan-passing artifact to staging ECR but never mutates ECS. The fixture acceptance
uses Chromium, a disposable PostgreSQL database, Valkey/Celery and in-memory storage/mail;
it does not prove cloud storage, the ECS queue or an SES integration is live.

The Stockholm staging stack `deploy/ecs/school-pilot-staging-storage.yml` is a reviewed
candidate, not deployed. Before executing it, confirm account Region eligibility, approved
budget, the dedicated pilot task role, and a private staging database/Valkey config.
The Stockholm staging setup is for synthetic records; bucket location by itself is not
proof of the residency or privacy of all learner information.
The KMS key and bucket are retained on stack teardown; do not configure automated
retention or introduce real learner data until privacy and legal review. Run one
restricted disposable worker on existing staging compute, verify S3 checksum and signed
access under its exact task role, and verify an authorized SES test recipient only.
Prove ECS ingress routes `/schools/` correctly without exposing production data.
For a later cutover, keep the existing active task definition and require health and
rollback evidence on the exact digest. Do not scale or pause unrelated staging services.

### Learner setup audit and admin notices

Django Admin → **Learner enrollments** (MFA-verified superusers only) distinguishes
a setup email accepted by the mail server from verified use of its one-time link.
Inbox placement is not claimed. A preview or link scanner does not trigger the
event. Only a successful account setup records use and queues admin alerts.
The alert contains an authenticated Django Admin link, not a learner's contact
details, the setup link or a password.

On verified staging only, opt active superusers into **Upload alerts** and set
`SCHOOLS_SETUP_ADMIN_ALERTS_ENABLED=true` alongside the existing setup and email
flags. The web and worker must use the same securely managed Django secret used
for setup recipient verification; do not enable mail while the worker uses an
independent bootstrap secret. Enabling alerts does not send alerts for past
redemptions. Pending or definitely unsent notices can be re-queued with
`python manage.py retry_school_setup_admin_alerts`. An uncertain SMTP submission
is not automatically resent. External sending remains off in the current school
worker deployment.


## Extended school brief: staging-safe rollout plan

### Implementation decisions and what must be verified

| Area | Decision / state |
|---|---|
| Institution directory | DBE workbook attribution is shown in the pilot. The tested reference sources are DBE Q3 2025 (25,527 schools), DHET (50 TVET parent colleges), and a Gazette naming 9 CET colleges. Importable does not mean loaded in ECS. Use the current authoritative nationwide TVET campus extract before enabling campus claims, the official CET identifier crosswalk before self-claims, and an EMIS-linked IEB client list before adding IEB labels. No invented codes or affiliation by name-only match. |
| Institution and grades | Separate sector and exam body, with verified classification required. A public school requesting IEB reaches review. An unlisted record cannot upload until approved. The active `GradeLevel` catalogue, not UI constants, validates rows. CET Level 4 is a configurable label. |
| Pricing | The sector catalogue seeds R450 per learner per month and twelve months for each of four sectors. Opt into it with `SCHOOLS_SECTOR_PRICING_ENABLED` after reviewing existing exam-body prices; this deliberately does not rewrite invoices or silently replace existing tariffs. Staff can edit the sector catalogue; invoice numbers and coverage are frozen at issue/settlement. |
| Upload and consent | Celery/Valkey and the dedicated `school_uploads` queue are retained. The existing upload workflow validates CSV/XLSX, archives source/converted bytes and processes a confirmed clean batch atomically. Failed uploads retain private originals for audit; a storage write failure creates no learners. School actors attest consent for minors; students do not self-claim their school. |
| Learner accounts | Keep the previously approved one-time setup links instead of emailing temporary passwords. Learners can sign into the school pilot with their own uploaded/verified email or generated username. Guardians' addresses do not become shared logins. Adult terms and payment coverage still gate pilot access. The mail audit records SMTP acceptance and successful redemption, not inbox placement or tracking-pixel hits. |
| Sponsorship and payment | Keep the redacted sponsor projection, settlement verification and PayFast Sandbox guard. No live charges in tests. A paid school seat does not yet provision a Supabase identity or enroll the learner in existing separately paid courses, bookings or videos. That requires a trusted account link and explicit service entitlements before representing broad website access. |
| Activity | Server-side `ActivityLogger` uses controlled event names and opaque UUID/integer references, UTC timestamps, score/duration limits, role checks, consent, and isolated write failure. It wires actual school learner and authenticated Django tutor sign-in/sign-out. Other lesson, video, homework, assessment and attendance event types are available to first-party server hooks; the main Supabase/student-and-tutor dashboards are not yet connected. No speculative activity or cross-account mapping by email. Rows cannot be edited through Admin; PostgreSQL checks updates (aside from anonymising a removed learner relation), and privileged privacy erasure remains possible. |
| Private reports | One run per prior Friday-to-Friday half-open SAST week, three private XLSX files, per-role/previous-week totals, and bounded retries. A private per-run notification outbox is separate from the existing upload-only `NotificationLog`. Superuser notifications contain aggregates and an authenticated Admin link, not learner data or files. Authenticated, MFA-verified superusers receive an audited five-minute download link. The audit proves issuance; S3 access logging would be needed to prove the object was fetched. |
| Backup | Separate recovery app, read-only protected history, verified HTTPS database connection, checksum validation, optional dedicated scheduled-task image, separate-account Cape Town private versioned governance-lock target and disabled schedules. No new account, key, replication, backup object, or schedule was provisioned. See [recovery runbook](../../docs/school-pilot-backups.md). |
| Residency and deployment | Stockholm stays a synthetic staging environment for this change. Do not copy real learner information or enable real reports/backups without independently verified Cape Town data location across DB, compute, storage, backups and relevant logs/mail and owner approval. Configuration flags are technical gates, not legal sign-off. No production rollout is implied. |

### Configuration and service setup

- **School web and upload worker:** keep the existing staging-only pilot variables
  above. Run the app and `celery -A amaris_cms worker -Q school_uploads --loglevel=INFO`
  as separate ECS services. Keep SES notifications and lesson/course route changes off
  until the private deployment gates and real recipient authorization have been verified.
  Use the same securely provisioned Django secret across the school web and trusted
  worker before enabling setup links.
- **Pricing:** `SCHOOLS_SECTOR_PRICING_ENABLED` off by default. Manage approved
  rates in Django Admin → Sector pricing and verify a new invoice in Sandbox before
  switching, without rewriting issued invoices.
- **Activity:** `SCHOOLS_ACTIVITY_ENABLED=false`, `SCHOOLS_SYNTHETIC_ACTIVITY_ONLY=false`,
  `SCHOOLS_ACTIVITY_DATA_REGION` empty, and `SCHOOLS_ACTIVITY_RESIDENCY_VERIFIED=false`
  by default. A deliberate synthetic test requires staging plus the fixture-only
  flag and reserved `example.test` addresses. Real activity additionally checks
  the task's `AWS_REGION=af-south-1`. Do not use a browser event payload as a
  proof of attendance, time spent, consent, actor role or course access.
- **Reports:** `SCHOOLS_REPORTS_ENABLED`, `SCHOOLS_REPORTS_SCHEDULER_ENABLED`,
  `SCHOOLS_REPORTS_EMAIL_ENABLED` and `SCHOOLS_REPORTS_RESIDENCY_VERIFIED` are off.
  `SCHOOLS_REPORTS_SYNTHETIC_ONLY` defaults to true. Supply
  `SCHOOLS_REPORTS_REGION`, `SCHOOLS_REPORTS_BUCKET` and
  `SCHOOLS_REPORTS_KMS_KEY` for the dedicated `school_reports` alias. Set
  `SCHOOLS_REPORTS_ADMIN_ORIGIN` to the approved HTTPS Admin host;
  `SCHOOLS_REPORTS_RECIPIENTS` optionally narrows the active superuser list.
  `SCHOOLS_REPORTS_MAX_ROWS` (100,000) and `SCHOOLS_REPORTS_MAX_FILE_BYTES`
  (100 MiB) set per-run limits. `SCHOOLS_REPORTS_ALLOW_TEST_STORAGE` must stay
  false outside a disposable test configuration. The ECS role needs
  `s3:GetBucketLocation`, prefix-scoped read/write for `reports/`, and separate key
  permissions, not object deletion.
- **Report schedules and email:** run a separate Celery worker on `school_reports`
  and a single approved Beat scheduler; enabling the report schedule sets Friday
  07:00 Africa/Johannesburg (05:00 UTC). Do not run a second scheduler for the
  same report. Before enabling delivery, configure the approved SES SMTP endpoint,
  TLS, verified sender, and secrets through the ECS task environment
  (`EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`,
  `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`). Use synthetic, controlled recipients
  first, never a real class list.
- **Backups:** use the separate `deploy/ecs/Dockerfile.school-recovery` task image with
  a reviewed Alpine Django release digest for `AMARIS_APP_BASE` and
  compatible PostgreSQL `PG_MAJOR`. Build/scan it before use; never install recovery
  tools in live web containers for this feature. The [runbook](../../docs/school-pilot-backups.md)
  enumerates account, bucket, KMS, CA, source and restore environment variables.
  The [disabled schedule template](../../deploy/ecs/school-cape-town-backup-schedules.yml)
  uses `Africa/Johannesburg` explicitly. See the
  [AWS scheduling documentation](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/tasks-scheduled-eventbridge-scheduler.html)
  for scheduler task role requirements. No restore command takes a live target
  database URL.
- **Release:** apply pending migrations first on a disposable PostgreSQL fixture,
  confirm RLS and five-minute links, and review the organisation's data-flow and
  rollback checklist before touching existing ECS services. Where an official list
  is missing, leave its claims pending. Existing staging capacity and the
  production website are not modified by this implementation.
