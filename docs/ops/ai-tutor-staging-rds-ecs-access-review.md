# Review only: staging ECS application database credential

The read-only ECS preflight found that AWS Organizations permits the SSM request, but the web and worker **execution roles** do not have an identity policy allowing it. This is separate from the Organizations deny on S3, which affects the **task roles**.

Before an isolated staging candidate is launched, an authorized IAM owner can add the following identity statement to only the exact existing execution roles assigned to the staging Django web and worker task definitions. Resolve the account ID from the staging environment. Do not attach the statement to any production, CI, task, or EC2 role.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadOnlyDedicatedStagingApplicationDsn",
      "Effect": "Allow",
      "Action": "ssm:GetParameters",
      "Resource": "arn:aws:ssm:eu-north-1:<staging-account-id>:parameter/amaris/staging/app-postgres/rds/runtime",
      "Condition": {
        "StringEquals": {"aws:RequestedRegion": "eu-north-1"},
        "Bool": {"aws:SecureTransport": "true"}
      }
    }
  ]
}
```

Use the exact String parameter ARN as the ECS `DATABASE_URL` secret reference and enable the RDS guard only on the isolated approved candidate. The runtime cannot read the migrator parameter and neither task should receive it. The current generated parameter is a Standard SecureString encrypted with the default SSM key, so do not add broad KMS permissions. If later changed to an approved customer-managed key, re-evaluate narrowly scoped decrypt access separately.

Preview both action/resource pairs, then verify the allowed runtime reference and still-denied migrator in a bounded candidate task without logging secret values. Verify the database name and role inside the task over hostname-validated TLS. Leave existing services, the Assistant alias, Airflow connection, Celery queue and production untouched until the release gate is met. Do not point the live web tasks at the empty RDS database.
