# Django and Celery on AWS ECS

Stockholm staging runs the website in an ECS service and uses a separate singleton ECS service for the Celery worker and Beat scheduler. The services use shared private Valkey, the staging Supabase project, and task secrets from AWS Systems Manager Parameter Store.

Use the protected AWS staging release workflow to publish tested ARM64 image digests to ECR. Verify the ECS deployment, PostgreSQL and Valkey health, the worker and Beat, and CloudWatch alarms before promotion. Keep each environment's connection settings and payment credentials separate.

Production deployments require the protected production release process and its database, rollback and acceptance checks.

## Staging server costs

Turn staging on and off with the `AWS staging servers` workflow on `main`, not by selecting every server in the EC2 console. The console also starts servers that were replaced, and those are billed while they run nothing.

- `report` lists each server, its ECS tasks and its monthly price. It changes nothing.
- `stop-idle` stops replaced servers. It refuses if one of them has an ECS task or a public address.
- `stop-all` turns staging off. The staging site goes down. Disks, the load balancer and the database are still billed.
- `start` turns on only the servers staging needs.

`amaris-ecs-staging-second-host` shows no ECS tasks but runs the shared Valkey, which holds the cache and the job queue. Do not remove it as unused. When a server is added or replaced, update the two lists in `deploy/aws/staging_servers.py`.

## Production cache and NAT gateway

The production Valkey and NAT gateway were deleted on 23 December 2026 because production runs nothing on ECS yet and both were empty. The rest of the `amaris-production-runtime` stack is unchanged, including the reserved outgoing address. Before a production launch, update that stack from `deploy/aws/production/runtime-dependencies.json` with `EnablePaidRuntime=true`. The cache gets the same name and password but starts empty.
