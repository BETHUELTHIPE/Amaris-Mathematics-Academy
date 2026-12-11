# Amaris retention dashboards

**Students Customer Churn** and **Tutors Churn** are available to Django superusers from the Admin home page. They use recorded operational signals to prioritise follow-up. The score adds the weights of the recorded signals, caps the result at 100, and flags scores of 60 or more as high risk. Measuring actual churn requires recorded dropout and resignation outcomes.

Students with verified purchases can be flagged for inactivity, stalled checkout, recorded missed classes, open paid video requests, and payment review. Tutor signals cover reductions in teaching or content work, missing availability, payout friction, open assigned requests and resignation notices. Approved leave suppresses the inactivity and availability signals. The video signal measures days waiting and can be reviewed against the quoted delivery estimate.

The optional `shared-airflow` backend Docker stage uses the existing single Airflow runtime with isolated PostgreSQL metadata. All web replicas may read the resulting Django snapshots. Enable Airflow on one designated task only. The existing metadata and memory readiness checks apply. The default image stage continues to run Django. Example build command from the repository root

```bash
docker build --build-arg AMARIS_IMAGE_VARIANT=shared-airflow backend
```

## Lower-memory sidecar candidate

Build with `--build-arg AMARIS_AIRFLOW_INCLUDE_FAB=false` as well as `AMARIS_IMAGE_VARIANT=shared-airflow`. Set `SERVICE_ROLE=airflow` and use the command `python /app/ops/shared_airflow/run.py airflow-only`. Run one sidecar alongside the designated web task with shared loopback networking and a separate container memory limit. The sidecar has a loopback task execution API without the Airflow UI. Django Admin shows the churn snapshots written by the tasks. Set `PORT` to the co-located Django port and share the dedicated churn key with that task.

This mode processes the packaged DAG bundle once during startup and starts the scheduler after the private execution API completes a verified TLS handshake. Bake any DAG changes into a new image and restart the sidecar to load them. The sidecar keeps task history and scheduling state in PostgreSQL across restarts. For explicit database setup and commands, append `migrate` or `cli <arguments>` to the `airflow-only` command and run those in a separate maintenance invocation, outside the running sidecar's memory limit.

Use the isolated PostgreSQL role and schema, TLS, and narrow secret scopes. Native ARM64 passes at 512 MiB without swap and has hit the memory limit at 448 MiB without swap. The smoke test compares 416 MiB and 448 MiB of RAM with a separate 128 MiB swap limit, using 512 MiB without swap as a control. Only the higher-headroom staging host had swap enabled at inspection. When evaluating a swap-backed candidate on ECS EC2, a per-container `linuxParameters.maxSwap` bounds swap use to the tested setting. Recheck memory, swap availability, and website latency under load before activation, and verify ECS can read the dedicated metadata secret.

Synchronise Django migrations before enabling the DAG. Inject a unique random secret of at least 32 characters as `AMARIS_CHURN_REFRESH_KEY` in the selected task. The runtime passes only that dedicated key and the loopback endpoint to Airflow. The task does not receive Django database credentials. Keep the Airflow metadata and runtime configuration in the existing private secret store.

Unpause `amaris_churn` in the existing Airflow runtime. It runs every six hours UTC, serialises runs and uses the same database snapshot for retries within a refresh window. For an isolated manual check, use `python manage.py refresh_churn`. The dashboards show the last successful run and flag stale results. Account-level snapshots are kept for one day, and the history chart uses daily aggregate counts.

## Student learning check-ins

`amaris_student_churn_followups` reviews the latest fresh snapshot daily at 09:00 South African time. Enable it in the same Airflow runtime after synthetic email acceptance. Set `AMARIS_CHURN_FOLLOWUPS_ENABLED=true` on the designated Airflow web task, notification worker, and Beat. Set `AMARIS_CHURN_FOLLOWUP_ADMIN_EMAIL` to the academy operations mailbox, or use the configured `BOOKING_ADMIN_EMAIL`. Django uses `PUBLIC_SITE_URL` for the dashboard and opt-out links. Use the academy’s public HTTPS site and confirm it routes the preferences path to Django.

Airflow queues the first check-in for active, high-risk students. The existing notification worker delivers the matching copies to the student and academy and keeps the send times independently. Each subsequent student copy waits at least 14 days from the previous send and requires a fresh high-risk assessment. Students can stop check-ins from the email. The Students Customer Churn dashboard shows the last student send and pending admin copies. Disable the environment flag to pause the queue and outgoing check-ins.
