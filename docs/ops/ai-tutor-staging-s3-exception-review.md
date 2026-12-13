# Review only: private AI Tutor S3 access on AWS staging

This draft does not change AWS. It is for the AWS Organizations administrator to review together with the exact SCP attached to the staging account or inherited from its organization path. AWS Organizations does not allow an IAM Allow statement to override an SCP Deny.

## Exact permitted scope

- **Principals:** only the current ECS **task roles** (not execution, deployment, EC2 or production roles) for `amaris-web-staging-stateless` and `amaris-staging-singleton-jobs` in the `amaris-ecs-staging` cluster in Stockholm. Resolve the exact IAM ARNs from those live task definitions immediately before review.
- **Resources:** only object ARNs within `arn:aws:s3:::<existing-staging-homework-bucket>/students/math-tutor/v1/*`. Resolve the bucket from the existing staging SSM parameter `/amaris/staging/math-tutor/s3-bucket`; verify AWS account ownership and all four S3 Block Public Access settings before any grant.
- **Actions:** `s3:GetObject`, `s3:PutObject`, `s3:AbortMultipartUpload`, `s3:ListMultipartUploadParts`; `s3:DeleteObject` only to discard or clean up objects within this prefix when required by the reviewed application. Nothing at bucket scope: no `ListBucket`, ACL, policy, bucket configuration or public/anonymous permissions.
- **Network:** HTTPS from the existing staging S3 gateway endpoint. Server uses AES256 when starting an upload or writing finished media. Do not impose a header on individual multipart upload parts that cannot send it; preserve the private bucket's encryption and public-access controls.

An Organizations administrator should identify all matching Deny statements and review how to exclude only the intersection of those two task roles, exact object prefix, required actions and intended network context. Preserve every denial for requests outside that intersection and any inherited region/security restrictions. Do not detach the organization policy, add a broad Allow, or exempt either role from S3 controls globally. The workload role policies still require matching least-privilege permissions.

## Approval and acceptance

Before applying, retain the current version and rollback procedure. After an authorized change, using synthetic fixtures only, prove multipart create, retry, list and complete, verification of the rendered MP4 checksum, owner-only browser playback and byte ranges, and cleanup. Confirm the two roles still cannot use AI Tutor operations on another prefix or bucket (use read-only checks or harmless isolated fixtures), and that unauthenticated direct S3 reads, signed-out users and different student accounts are denied. Record both staging task roles; do not confuse IAM simulation with actual object acceptance. Do not deploy the student-facing feature before the full AWS release gate passes.

Reference: [AWS Organizations SCPs](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html).
