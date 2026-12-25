# The Airflow image staging runs, with this repository's checks and start-up. Airflow itself, its
# database driver and Amazon's certificates stay as they are, so no database upgrade is involved.
# Build from this folder: docker build -f staging.Dockerfile --build-arg BASE=<image@digest> .
ARG BASE
FROM ${BASE}
COPY --chmod=0644 run.py ecs_task.py workflow_catalog.py /app/ops/shared_airflow/
COPY --chmod=0644 ecs-dags/amaris_workflow_audits.py /app/ops/shared_airflow/ecs-dags/
