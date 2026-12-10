# Amaris Mathematics Academy: whole-site CloudFormation

This is an **AWS-only reference and recovery stack** for Amaris. It describes a separate environment, not an import of the deployed AWS staging site. By default the template is review-only, does not make an application deployment, and does not enable CloudFront. Do not use it to replace the existing website, or run a stack update against its existing CloudFormation stack names.

## What the bundle covers

| Layer | Template |
| --- | --- |
| Network | Two availability zones, private/public subnets, private ECS tasks, one public NAT gateway, S3 gateway endpoint and security groups |
| Edge | Internal ALB with separate Django/Next targets and optional CloudFront HTTPS through a VPC origin. Dynamic application responses are not cached. |
| Runtime | ECS web role (Next.js, Django and the private Nginx gateway), notification worker and singleton scheduler, private encrypted Valkey. Runtime task definitions and services are in `application.yml`. |
| Release | ECR repository with immutable tags and scan-on-push; tasks accept digest-pinned ARM64 images. Promotion, data migration and rollback acceptance remain separate release steps. |
| Storage | Versioned private S3 media with encryption, HTTPS enforcement and cleanup of unfinished multipart uploads. The media bucket is retained on stack removal. |
| Operations | CloudWatch logs/container insights, health/ALB alarms, an SNS topic, X-Ray write permission. Confirm actual traces and attach an approved SNS recipient separately. |

One NAT matches the current budget-shaped design, but is a single egress dependency; price a second NAT before enabling it. CloudFront, NAT, ALB, Valkey, task compute, monitoring, and storage may incur charges. Confirm the forecast, the account, and the intended stack names before running a change set. CloudFront is off until AWS clears the account verification issue and the origin-facing prefix is verified for the region.

## Values and data managed outside CloudFormation

- Supabase remains primary for PostgreSQL/Auth and is the supported secondary file store; this stack does not provision another database or move customer data. Use isolated, approved project credentials for the recovery environment. An approved RDS replica, if required, is a separate reviewed and restore-tested change.
- Set the public HTTPS hostname and permitted Auth and payment return URLs to the verified host. Never reuse live credentials for an isolated test. DNS, provider-side Zoom/PayFast/Paystack settings, SMTP configuration, inbox delivery, and GitHub protected-environment approvals are not created by this stack.
- Create the two existing-task-compatible SecureString runtime parameters in the same region after reviewing the application module's required keys; use paths for the new environment, not a shared/prod parameter. Keep the values out of GitHub and use separate read and deployment roles. The root passes only parameter ARNs, never passwords. If using a customer-managed key, supply its ARN and permit the execution role on the key policy.
- The root outputs the new Valkey endpoint and the ARN of its generated password, and the name of the new S3 media bucket. Retrieve the values privately as needed for the runtime parameters. Use TLS for Valkey URLs. Confirm file mirroring and recovery limits independently; a successful S3 upload is not evidence of a Supabase backup.
- Configure the real sender/alert recipient only after approval. A CloudWatch alarm marked healthy is not proof of inbox delivery or rollback.

## Validation and first release

1. Review the [live stack ownership map](existing-stack-map.md). From the repository root validate the bundle with `cfn-lint -r eu-north-1 -i W3002 -t deploy/aws/whole-site/root.yml deploy/aws/whole-site/application.yml`.
2. To **prepare only** a separate recovery environment, package the local child template using an approved private artifacts bucket. This uploads template files but does not create resources:
   ```sh
   aws cloudformation package --region eu-north-1 \
     --template-file deploy/aws/whole-site/root.yml \
     --s3-bucket YOUR_APPROVED_PRIVATE_RELEASE_BUCKET \
     --s3-prefix amaris/whole-site/REVIEWED_COMMIT \
     --output-template-file /tmp/amaris-whole-site.packaged.yml
   ```
3. Prepare a create change set in the approved account. Set `DeploymentIntent=create-separate-environment` only for the reviewed new environment. Start with `DeployApplication=false` and `EnableCloudFront=false`. Check that all changes have the chosen new stack owner and that no existing resource is being imported or updated. Review IAM and any cost-bearing resources. Do not execute if the change set cannot be reviewed.
4. On the new isolated environment only, prepare the private runtime parameters and verify the source and digests of all three images. If the account is cleared for CloudFront, provision and verify the HTTPS hostname before updating runtime callbacks, and then turn `DeployApplication=true`. Keep one scheduler; do not point both environments at the same notification queue.
5. Verify the exact service revisions, private access, Auth links, Sandbox payment and invoice flows, worker/mail test delivery, monitoring, backup and restore, and an alarm-triggered rollback. This is intentionally a two-phase bootstrap; it does not imply that the new site or the already deployed site has passed any of these gates.

The deployment model here is a **new private Fargate ARM64 recovery environment**, not a copy of the deployed two-host EC2 stage. Preserve an ongoing ECS rollout and use its existing release mechanism. Upgrade existing queues, secrets, log groups or load balancers in place only under the correct owner and with a separate approval.
