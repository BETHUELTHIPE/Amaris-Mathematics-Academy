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

The live cache and job queue run on `amaris-ecs-staging-private-16gib` as the ECS service `amaris-staging-valkey-recovery`. `amaris-staging-singleton-jobs` runs the worker and the scheduler. Keep both services at one task, so ECS starts them again after the servers are stopped and started. After a `start`, check that both are running.

`amaris-ecs-staging-second-host` and the four replaced servers were removed on 25 December 2026. A snapshot of each disk, named `<server>-last-copy`, is kept until 25 January 2027.

Before replacing either 16 GiB server, move what is stored only on its disk. `amaris-ecs-staging-private-16gib` holds the live queue data and its settings, and `amaris-ecs-staging-public-16gib` holds the Airflow relay and monitoring settings. Several services are also tied to one server by its ID.

Every image a running service uses has an `inuse-` tag in the `amaris-staging-frontend` registry, and the clean-up rules keep those tags. Add an `inuse-` tag to any new image a service starts using, or the rules may delete it.

When a server is added or replaced, update the two lists in `deploy/aws/staging_servers.py`.

### Website copies

Both website copies run on the two 16 GiB servers. Each container keeps its hard memory limit (backend 8192 MiB, frontend 4096 MiB), and ECS places it by a smaller `memoryReservation` (backend 1024, frontend 768, proxy 24). Keep the reservations in new task definitions: without them, a blue-green release does not fit on these servers. The service spreads its copies across zones and servers instead of requiring a separate server for each.

Each server has room for three tasks with their own network address. A release needs two free places, and Airflow, the upload worker and the two live copies use the other four.

A release pauses at `POST_TEST_TRAFFIC_SHIFT`. Check the new copies on the test route, then continue the deployment. If nobody answers, ECS rolls it back.

## Production cache and NAT gateway

The production Valkey and NAT gateway were deleted on 23 December 2026 because production runs nothing on ECS yet and both were empty. The reserved outgoing address was released on 25 December 2026; the update below creates a new one. The rest of the `amaris-production-runtime` stack is unchanged. Before a production launch, update that stack from `deploy/aws/production/runtime-dependencies.json` with `EnablePaidRuntime=true`. The cache gets the same name and password but starts empty.

## Databases on Amazon RDS

- **Staging** has used RDS since 23 December 2026: database `amaris_web_staging` on `amaris-staging-postgres-secondary`. The website and background jobs take the login from Parameter Store `/amaris/staging/app-postgres/rds/runtime` and replace the database name in their start scripts. The `DATABASE_URL` line in `/amaris/aws-staging/backend` still names Supabase.
- **Production** has a private server, `amaris-production-postgres`, from `deploy/aws/production/database.json` (stack `amaris-production-database`). Its database `amaris_production` is a copy of the Supabase data from the backup of 23 December 2026. No site uses it yet. The login is in `/amaris/production/app-postgres/rds/runtime`, and only production ECS tasks can reach the server.
- Sign-in accounts, stored files and the staging assistant history stay in Supabase. The production copy leaves out the link from `student_profiles` to the Supabase sign-in table, and the Supabase access rules.

At a production launch, stop writes to Supabase, reload the database from a fresh backup, run the migrations, and set `AWS_RDS_DATABASE_HOST` and `DATABASE_SSL_REQUIRED=true` without `SUPABASE_PROJECT_REF`. The production execution role can read only `/amaris/production/database-url`, which still names Supabase, so update that value or the role in `deploy/aws/production/application-identity.json`.
