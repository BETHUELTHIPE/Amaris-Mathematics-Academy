# Django and Celery on AWS ECS

Stockholm staging runs the website in an ECS service and uses a separate singleton ECS service for the Celery worker and Beat scheduler. The services use shared private Valkey, the staging Supabase project, and task secrets from AWS Systems Manager Parameter Store.

Use the protected AWS staging release workflow to publish tested ARM64 image digests to ECR. Verify the ECS deployment, PostgreSQL and Valkey health, the worker and Beat, and CloudWatch alarms before promotion. Keep each environment's connection settings and payment credentials separate.

Production deployments require the protected production release process and its database, rollback and acceptance checks.
