# Staging source settings (AWS SSM Parameter Store)

`deploy/aws/staging-config.py` builds the staging runtime files from encrypted SSM parameters.
Nothing is read from any other hosting provider.

Path: `/amaris/aws-staging/source/<SETTING_NAME>` (type `SecureString`, standard tier, at most 4096 bytes each).
Override the prefix with `STAGING_SOURCE_SSM_PREFIX` if needed.

| Setting | Required | Notes |
|---|---|---|
| `SUPABASE_URL` | yes | must be the isolated staging project |
| `DATABASE_URL` | yes | must point at the isolated staging project (`db.<ref>.supabase.co` or its pooler) |
| `SUPABASE_S3_ACCESS_KEY_ID` | yes | staging storage credentials |
| `SUPABASE_S3_SECRET_ACCESS_KEY` | yes | staging storage credentials |
| `SUPABASE_PUBLISHABLE_KEY` | yes, unless the workflow secret `STAGING_SUPABASE_PUBLISHABLE_KEY` is set | |
| `DATABASE_SCHEMA` | no | must be `public` if set |
| `SUPABASE_STORAGE_ENABLED`, `TUTOR_BANK_FERNET_KEY` | no | copied through when present |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `DEFAULT_FROM_EMAIL` | no | SMTP is enabled only when host, user and password are all present |

## Seeding (once, from a trusted machine)

Values are read from stdin so they never appear in the process list or shell history:

```bash
printf '%s' "$VALUE" | deploy/aws/put-staging-source.sh DATABASE_URL
deploy/aws/put-staging-source.sh SUPABASE_S3_SECRET_ACCESS_KEY < ./secret.txt   # then delete the file
```

## IAM

The AWS identity used by `aws-staging-release.yml` needs, in addition to what it already has on
`/amaris/aws-staging/backend` and `/frontend`. That identity is the role in `AMARIS_AWS_ROLE` when it is set, otherwise the IAM user behind the `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` secrets:

```json
{
  "Effect": "Allow",
  "Action": ["ssm:GetParametersByPath", "ssm:GetParameter"],
  "Resource": "arn:aws:ssm:eu-north-1:<account-id>:parameter/amaris/aws-staging/source*"
}
```

Plus `kms:Decrypt` on the key if the parameters use a customer-managed key (the default `alias/aws/ssm` needs nothing extra).
The ECS task roles must **not** be granted this path: only the generated `/backend` and `/frontend` parameters are mounted into tasks.
