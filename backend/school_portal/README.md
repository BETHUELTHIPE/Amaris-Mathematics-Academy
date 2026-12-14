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
- Use the signed-in Django school workspace independently of the existing Supabase student
  workspace. Do not grant access to existing student services based on an email match.
  Unresolved: identity binding, guardians with multiple email-less learners, one-time learner
  onboarding, adult first-login consent, an entitlement policy when a school adds learners
  after invoicing, and tests through the real student services. This candidate does not create
  active student accounts or unlock services when an invoice is paid.
- Prefer one-time, expiring set-password links to emailed passwords. A reusable initial
  password is a secret that would remain in mailboxes and cannot be safely retried after a
  worker crash if the system stores only hashes. The candidate does not email learner
  credentials. Agree the first-login flow and account adapter before enabling invitations.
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
2. Provision a **private** af-south-1 bucket (placeholder `amaris-admin-uploads`), block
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
| `SCHOOLS_UPLOAD_BUCKET`, `SCHOOLS_UPLOAD_KMS_KEY` | Both required; no local file fallback. |
| `UPLOAD_RETENTION_DAYS` | Optional policy; default no automatic deletion. |
| `SCHOOLS_PAYFAST_SANDBOX_ENABLED` | Default false; cannot enable a live merchant. |
| `SCHOOLS_PAYFAST_SANDBOX_MERCHANT_ID`, `…_MERCHANT_KEY`, `…_PASSPHRASE` | Sandbox secrets from managed environment only. |
| `SCHOOLS_PAYFAST_SANDBOX_SOURCES`, `SCHOOLS_PAYFAST_TRUSTED_PROXIES` | Verified CIDRs as comma-separated values; empty is fail-closed for ITNs. |
| Existing `DATABASE_URL`, `DJANGO_SECRET_KEY`, `CELERY_BROKER_URL` and Django email environment | Use staging-only values and restricted runtime roles. |
