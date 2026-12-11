# ECS staging Airflow rollout notes

Do not replace the running Django backend with this test image. The source for the known-good shared Airflow image differs from the active ECS website and the two existing replicas must remain online. This candidate is for private verification only.

1. Keep the health DAG paused until the dedicated PostgreSQL metadata role, private schema, encrypted backup and TLS are verified. Do not point Airflow at Django's database credentials or schema.
2. Run a singleton with an independently verified CPU/memory and ENI budget. Do not start the shared Airflow scheduler in both website replicas; preserve the current Django and Celery service definitions.
3. Bind the Airflow API privately. Connect the Django Admin monitor only via an authenticated read-only API, with TLS verification and restricted network access. The test site's Django process is not the live admin and must never receive live traffic.
4. Boot a staging-only canary, verify schedule, task output, read-only Admin and unauthorized access, then verify clean stop and original site/job health. Do not declare production readiness from this image/test.
