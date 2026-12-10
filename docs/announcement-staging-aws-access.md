# Staging Announcement media: private S3 approval gate

This is a proposed staging-only change, not a deployment or an applied IAM policy.

## Verified
- The web service uses the existing academy media bucket in Stockholm. The bucket is encrypted and versioned, with all four public-access blocks enabled and no public bucket policy.
- The running Django backend has no Announcement/CMS storage binding. The current announcement adapter requires private S3-compatible CMS storage; a staging configuration and real app-to-storage acceptance test are still needed.
- The deployed staging ECS **task role** was denied S3 GetObject and PutObject on the proposed `marketing/announcements/` prefix. AWS IAM simulation reported `explicitDeny` and `AllowedByOrganizations=false`. The stage homework bucket was also denied for this scope. Do not work around the denial using encrypted secret parameters, alternate identities, public bucket rules, or other prefixes.

## Requested scope for the AWS Organizations administrator
1. In Stockholm staging only, review the effective Organizations policies for the account that owns the running `amaris-ecs-staging-alb-web:44` task definition. Use AWS to identify the account and task role from this exact deployment rather than copying a credential. Do not change the task execution role.
2. Permit only the staging web task role, on the existing **staging** academy media bucket’s `marketing/announcements/*` object prefix, to call `s3:GetObject` and `s3:PutObject`. A role-level Allow cannot override an effective explicit Deny. Keep other principals, buckets, prefixes, and production unchanged. Do not make the bucket public or introduce static AWS access keys.
3. Re-run the read-only [AWS role simulation](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48651503623) or its workflow and independently verify both actions are allowed for that prefix and negative controls remain denied. Only if the stage-only change is approved, connect the app using its task identity, then use a disposable synthetic object and notice to verify upload, unsigned denial, signed playback and seeking, and expiry/unpublishing. Cleanup of a test object's known exact version requires separately scoped authorization; don't grant deletion permissions to the web role merely for a test.

Evidence: [bucket and task preflight](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48651282619/job/149527078455); [Organizations decision](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48651503623). No S3 object or release was changed by these audits.
