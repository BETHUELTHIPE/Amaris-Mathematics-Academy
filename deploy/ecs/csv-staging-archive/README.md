# Stockholm CSV backup preview (synthetic only)

- A **new, separate fixture bucket** accepts synthetic files under `csv-canary/` with lowercase `.csv`.
  Versioned S3 ObjectCreated events invoke Lambda. No existing bucket notification is modified.
- Lambda reads the exact input version, creates a private encrypted, versioned archive object,
  checks its checksum, then publishes a summary to encrypted SNS. It uses an opaque reference,
  never a filename, signed link, email address, row, password, or exception string.
- Version duplicates cannot replace a backup. SNS Standard/S3 may deliver duplicate notices;
  the opaque reference lets an operator reconcile them. Keep the original file until the backup
  has been confirmed. The preview accepts up to **32 MiB**, a Lambda test limit, not an S3 limit.
- S3 does not emit ObjectCreated for a failed PUT. The optional Django school upload failure
  hook invokes the same Lambda using its ECS task role. It accepts only the fixed Stockholm
  function ARN, synthetic school contacts and allowlisted reasons. Enable the environment
  variable `SCHOOLS_CSV_BACKUP_FAILURE_LAMBDA` only after granting that one Lambda ARN’s
  `lambda:InvokeFunction` to the intended staging role. No setting or IAM is enabled by this PR.
- A successful file upload/backup **does not** establish valid learner rows or a confirmed import.
  Django's existing validation preview remains the record of specific row errors.
- A separate archive is not a database backup and does not retroactively copy existing CSV files.
  Scope historical backfill by allowed bucket/prefix and source data residency before reading or
  copying anything. Existing real learners or historical CSV objects must not enter this preview.
- Build with `python build_template.py output.yml`, run `python -m unittest -v test_archive`
  and validate the generated template in Stockholm. Use an empty `AdminEmail` until the
  configured Django admin recipient and test wording are approved. An SNS email subscription
  requires its recipient to confirm. Verify real delivery by checking the inbox; do not infer it
  from SNS publish success.
- Staging acceptance after provisioning: put a uniquely named synthetic CSV; compare both versions'
  bytes/checksum, check unsigned denial, then test a separate synthetic application failure reason
  and verify both notices. Test unrelated inputs cause no backup or email. Do not use the preview
  for sensitive records. Live-source integration needs a reviewed allowed prefix, preserved notification
  configuration, corresponding narrowly scoped role and data-residency verification.

### Optional Amazon SES attachment canary

The existing SNS notices are unchanged. Set `SesRecipient` only in Stockholm
staging, and only after verifying the sender identity and the intended real
recipient when in the SES sandbox. The stack defaults to no SES permissions
or S3 event subscription. When enabled, upload only the approved synthetic
tutor fixture to `csv-ses-canary/<32-lowercase-hex>.csv`. This isolated prefix
archives the exact version to private encrypted S3, rereads the saved bytes,
and sends a single CSV attachment through SES v2. A successful SES attachment
does not also produce an SNS success email.

The content SHA-256 and sender/destination are pinned. No other data is allowed
in this attachment path. A conditional private S3 claim prevents duplicate
dispatch on event replay. SES transport retries are disabled: after an
uncertain SES result, reconcile the inbox and logs before authorizing a fresh
upload. Failures notify SNS with a safe reason, never a CSV. SES acceptance is
not proof of inbox delivery; inspect the received attachment and compare its
SHA-256 with the archive. No production or bulk learner data is supported.
