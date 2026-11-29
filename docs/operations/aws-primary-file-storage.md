# AWS primary file storage

Set `AMARIS_FILE_STORAGE=aws` on the Django web service and file-writing
workers after the environment passes cutover checks. The verified project
reference selects its dedicated private AWS bucket in Stockholm. Django keeps
the existing object keys under `students/`, `tutors/`, and `django-admin/`.
Legacy CMS keys retain the existing optional `cms/` prefix. Authorized reads
of older tutor applications can still find their files under the AWS admin
prefix, while new tutor applications use the tutor prefix.

Use a workload role where supported. For a host provisioned with dedicated
file credentials, use the server-side `AMARIS_AWS_FILE_*` settings. Scope the
identity to the environment bucket, match the resource owner, allow
`s3:ListBucket` for predictable absent-key responses, and grant only the
required object operations under the three file prefixes. Keep credentials
separate from Supabase S3 credentials. PostgreSQL and authentication still use
Supabase.

## Cutover

1. Confirm the active web and all writing workers are healthy and identified.
   Deploy the AWS-capable candidate with Supabase still selected. Test signed
   files with the candidate and the intended runtime identity.
2. Quiesce application file writers. Run the forward copy again and verify the
   completed manifest against the source and exact AWS versions. Confirm that
   all referenced historical files remain in the expected prefixes.
3. Update the existing mirror stack with `PrimaryProvider=aws` and confirm its
   Lambda environment and IAM policy. The reverse job reads AWS file versions,
   writes verified copies to Supabase, and records `manifests/aws-primary.json`.
   An earlier forward invocation may hold its lease until it finishes. Run a
   successful reverse scan before resuming writers.
4. Configure the web and writing workers for AWS in the same change window.
   Run signed-in upload and download acceptance for each role, verify signed
   links and the reverse copy, and resume writers.

To return to Supabase, quiesce AWS writers, complete and verify an AWS-to-
Supabase scan, then switch the app and the single scheduled copy direction
together. Preserve the AWS bucket and all versions. Files removed by the
application may remain available in recovery storage. Review the recovery
manifest and retention rules before restoring. Retire archived deployment
workflows that can reapply the pre-cutover copy direction.
