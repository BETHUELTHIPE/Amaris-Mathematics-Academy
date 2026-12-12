# Airflow UI on AWS staging: deployment gates

This patch is based on the backend image running on AWS staging. Django Admin
shows the Airflow card under Monitoring → Operations dashboard. A superuser can
launch the full UI from Operations or Student workflow trackers only after `AIRFLOW_UI_ENABLED=true` and a validated HTTPS
`AIRFLOW_UI_URL` are set. Airflow requires its own authentication; Django does
not embed it, forward a session, expose an API token, or fetch the configured URL.

## Student workflow dashboard

The Admin dashboard reads the academy's persisted workflow state directly from
Django and polls every 15 seconds while visible. The default overview shows up
to three recent records per tracker; each detail tracker has paginated history.
Click a learner's name or enter a profile ID to scope all applicable trackers.
The filter persists during refresh and pagination. Library publication remains
an academy-wide tracker. This dashboard does not treat an Airflow task run as
proof of a payment, successful Zoom attendance, playback, or delivery.

Airflow job history is separate. Its launch link stays hidden when not
configured; neither a failed Airflow service nor an unconfigured link should
stop the student workflow dashboard.

## Provisioning boundary

- Use one isolated Airflow runtime on the existing **private staging 16 GiB ARM64
  host**, not inside a web replica. Establish a monitored memory/CPU limit and
  fail closed on insufficient measured headroom. Do not add a host or open a
  public Airflow port.
- Use a separate Airflow metadata database on the existing private AWS staging
  PostgreSQL instance, subject to owner approval and verified private connectivity. Do not use the student
  Supabase credentials or change application grants. Set up a dedicated
  non-superuser login and a private schema; no CREATE ROLE, CREATE DATABASE, or
  BYPASSRLS privileges. Use a verified TLS connection and grant only the
  required permissions inside the dedicated database. Keeping the database
  separate avoids changing Supabase's existing extension grants.
- Store runtime credentials only in managed staging secrets; keep deployment
  settings off while provisioning. Manage Airflow accounts independently of
  Django. A shared or anonymous Airflow login is not an acceptance result.
- Use an operator-only HTTPS route with its own Airflow sign-in, keep product
  traffic unaffected, and avoid first exposing an unauthenticated UI on the
  staging public address.

## Acceptance before enabling the launch link

1. Verify the isolated metadata login and confirm it cannot read the application's
   tables or create public objects. Apply and verify Airflow migrations once.
2. Start API server, scheduler and DAG processor with no business DAGs enabled.
   Check metadata and component health. Prove one synthetic scheduled DAG and
   task run actually succeeds using the same deployed runtime.
3. Check the operator flow in a browser from Django Admin to the Airflow UI.
   Anonymous and ordinary Django staff must not see the link; Airflow must
   independently require login and reject Viewer writes.
4. Verify old staging URL, both web replicas, worker and scheduler remain healthy
   against the exact rollout. Test browser login, certificate and resource
   headroom before turning the dashboard link on.
5. Roll back by disabling the link and stopping the isolated runtime if needed.
   Keep the metadata and audit evidence; do not delete it to roll back the UI.

A sample memory budget or a successful GitHub Actions run is not a deployment.
No live credentials, environment changes, or migrations are included in this PR.

## Evidence for the unified candidate

- [PostgreSQL and mobile Chromium](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48989197890/job/150679575397):
  34 Django checks, real Django operator login, student filtering, refresh of a
  changed record without leaking another learner, and the independent launch
  link. The disposable PostgreSQL provisioning test also covers a non-superuser
  database owner and idempotent setup.
- [Current existing-host check](https://github.com/BETHUELTHIPE/Amaris-Mathematics-Academy/actions/runs/48988388494/job/150677055311):
  3459 MiB remaining in ECS reservations before Airflow. The initial private
  PostgreSQL connection was blocked; Airflow was not deployed by this check.

The isolated runtime and the Django page should be released separately, in
that order. Run Airflow with its own 2048 MiB cap and credentials, no application
database credential, no mail or real student DAGs in the initial smoke test,
and a private task network identity. Allow PostgreSQL only from that task
identity for ongoing service. The temporary private database-setup rule is
not a runtime network rule and must not remain open. Register an authenticated
operator ingress only after the runtime is healthy. Verify the native Admin
launch in a browser using a non-shared Airflow account, and verify that a
Viewer cannot trigger jobs. Enable scheduled student DAGs only as a separately
tested change.
