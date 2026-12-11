# Amaris retention dashboards

**Students Customer Churn** and **Tutors Churn** are available to Django superusers from the Admin home page. They use recorded operational signals to prioritise follow-up. The score adds the weights of the recorded signals, caps the result at 100, and flags scores of 60 or more as high risk. Measuring actual churn requires recorded dropout and resignation outcomes.

Students with verified purchases can be flagged for inactivity, stalled checkout, recorded missed classes, open paid video requests, and payment review. Tutor signals cover reductions in teaching or content work, missing availability, payout friction, open assigned requests and resignation notices. Approved leave suppresses the inactivity and availability signals. The video signal measures days waiting and can be reviewed against the quoted delivery estimate.

The optional `shared-airflow` backend Docker stage uses the existing single Airflow runtime with isolated PostgreSQL metadata. All web replicas may read the resulting Django snapshots. Enable Airflow on one designated task only. The existing metadata and memory readiness checks apply. The default image stage continues to run Django. Example build command from the repository root

```bash
docker build --build-arg AMARIS_IMAGE_VARIANT=shared-airflow backend
```

Synchronise Django migrations before enabling the DAG. Inject a unique random secret of at least 32 characters as `AMARIS_CHURN_REFRESH_KEY` in the selected task. The runtime passes only that dedicated key and the loopback endpoint to Airflow. The task does not receive Django database credentials. Keep the Airflow metadata and runtime configuration in the existing private secret store.

Unpause `amaris_churn` in the existing Airflow runtime. It runs every six hours UTC, serialises runs and uses the same database snapshot for retries within a refresh window. For an isolated manual check, use `python manage.py refresh_churn`. The dashboards show the last successful run and flag stale results. Account-level snapshots are kept for one day, and the history chart uses daily aggregate counts.

## Student learning check-ins

`amaris_student_churn_followups` reviews the latest fresh snapshot daily at 09:00 South African time. Enable it in the same Airflow runtime after synthetic email acceptance. Set `AMARIS_CHURN_FOLLOWUPS_ENABLED=true` on the designated Airflow web task, notification worker, and Beat. Set `AMARIS_CHURN_FOLLOWUP_ADMIN_EMAIL` to the academy operations mailbox, or use the configured `BOOKING_ADMIN_EMAIL`. Django uses `PUBLIC_SITE_URL` for the dashboard and opt-out links. Use the academy’s public HTTPS site and confirm it routes the preferences path to Django.

Airflow queues the first check-in for active, high-risk students. The existing notification worker delivers the matching copies to the student and academy and keeps the send times independently. Each subsequent student copy waits at least 14 days from the previous send and requires a fresh high-risk assessment. Students can stop check-ins from the email. The Students Customer Churn dashboard shows the last student send and pending admin copies. Disable the environment flag to pause the queue and outgoing check-ins.
