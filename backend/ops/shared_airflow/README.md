# Share the existing website container with Airflow

This is an optional ECS-compatible image variant. Django,
Airflow API, scheduler and DAG processor run as separate processes inside one
container and share its existing CPU/RAM. Docker-in-Docker, another VPS, paid
Airflow services, new disks and new database instances are not required by it.
Airflow and Django use different Python dependency environments.

Staging does not use this variant. It runs `ecs_task.py` from `staging.Dockerfile`, described in
`monitoring/staging/README.md`.

## What this changes

- Existing default Docker builds remain Django-only.
- Build the combined variant with:
  `docker build --target shared-airflow -t amaris-shared-airflow backend`.
- Build `backend/Dockerfile` with `AMARIS_IMAGE_VARIANT=shared-airflow` and configure runtime credentials through ECS task secrets. The image CMD starts the process supervisor.

## Existing persistent database required

Airflow needs persistent metadata independently of its container filesystem.
Use a private schema and dedicated restricted role on a suitable **existing**
PostgreSQL instance, after reviewing connection/storage capacity. This profile
does not provision a database or automatically create/alter production roles.
Never use SQLite or an ephemeral PostgreSQL process in the web container.

Set these managed runtime secrets:

| Variable | Meaning |
| --- | --- |
| SHARED_AIRFLOW_ENABLED | `true` only after capacity and staging checks |
| SHARED_AIRFLOW_DATABASE_URL | Existing PostgreSQL endpoint with dedicated metadata credentials, session/direct connection, TLS required off-host |
| SHARED_AIRFLOW_SCHEMA | Existing private schema owned by that role, e.g. `amaris_airflow` |
| SHARED_AIRFLOW_FERNET_KEY | Valid Airflow Fernet key, retained with metadata backups |
| SHARED_AIRFLOW_JWT_SECRET | Random runtime signing secret |
| SHARED_AIRFLOW_API_SECRET | Random runtime API secret |
| AIRFLOW_API_TOKEN | Short-lived Viewer-only service token, with renewal before expiry |
| AIRFLOW_MONITORING_ENABLED | `true` only after the read-only admin API passes |

The role must not be superuser, bypass RLS, create roles/databases, or access
application tables outside its schema. Preflight checks enforce these
boundaries. Keep the schema outside Supabase's exposed API schemas; no grants
to anon/authenticated. The backend database role is rejected for Airflow.
Check FAB tables, not only Airflow core tables, stay in the private schema.
No live Supabase changes have been made by this implementation.

After backup/restore and role-isolation review, migrate the Airflow schema
explicitly using `python ops/shared_airflow/run.py migrate` in the combined
image. Normal web startup only checks migrations. Create FAB operator/Viewer
identities through `python ops/shared_airflow/run.py cli users create` (omit
password arguments and use the CLI's secure prompt), and verify anonymous
denial and rejected Viewer writes. The `cli` adapter validates metadata
isolation and supplies the same isolated environment as the running services.
The launcher supplies `AIRFLOW_API_BASE_URL` and the local CA path to Django.
Only superusers may view `/admin/airflow/`.

## Capacity and release gate

Verify the selected image and ECS task memory before using this optional variant.

Airflow recommends at least 4 GB for its own typical deployment. Sharing a
2 GB container is therefore an experiment requiring actual measurement,
not a supported capacity claim. The CI image test caps this container at
2 GB with one Django worker, uses disposable databases, records peak memory and verifies website
availability while running a synthetic DAG. It must pass before considering
staging, followed by representative website load and real metadata isolation
checks. Passing a small smoke test does not establish production capacity.

The supervisor gracefully stops process groups on SIGTERM. An Airflow
preflight failure leaves Django running with the monitor unavailable; a
runtime Airflow process exit is logged while Django stays up. The whole
container remains a shared failure domain: an OOM kill can affect the website.
Local Airflow logs are ephemeral. Certificate trust is container-local and
the certificate lasts two years; deployments/restarts rotate it. Restart or
renew before expiry. Remote retention and automated token renewal must be
configured before treating this as production orchestration.

To roll back, first disable SHARED_AIRFLOW_ENABLED, restore the previous
verified image/native runtime and retain the private metadata schema. Do not
delete student tables, change existing services' billing plans, or drop the
metadata schema as part of an application rollback.
