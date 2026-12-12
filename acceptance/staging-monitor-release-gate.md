# Staging Monitoring Release Gate (two existing ECS hosts)

This is an operations checklist, not deployment authority. Only run on the
existing staging cluster; no production, host replacements, scheduler/Beat
changes, queue replay or public connection to a native monitor.

1. Recheck service revisions, exact image digests and per-host ECS memory/CPU
   reservations. Confirm that the ordinary blue-green safety window can overlap
   the old web task, new web task, and the persistent monitor tasks. A live-count
   or OS memory graph alone is not ECS placement evidence. Stop before scaling
   down any live staging service if any outage would need approval.
2. Configure stable private discovery for the native tools. Airflow's API
   stays loopback-only; a narrow sidecar/gateway in the same task may proxy
   only the verified UI paths to it, with TLS identity stable across task
   replacement. The task's SG must be source-restricted to the staging web
   service; no ingress from the internet, no Airflow execution routes. At the
   Django entrance, require superuser access before asking for separate native
   Viewer login, forward only the observed native cookies, and verify same-origin
   redirects. Do not forward the Django session, CSRF token or Authorization.
3. Verify Prometheus sees fresh samples for both web replicas and publishes
   all mandatory labels. Verify Grafana retrieves the same real samples by
   query, and Flower sees the actual fresh DB14 staging worker. Never connect
   the retained queue or let a native console manage worker state. Do not
   overwrite recovered state: migrate by copy and verify before changing
   application routes.
4. Provision exact staging log groups and the necessary stream prefixes, with
   retention; grant each dedicated execution role only CreateLogStream and
   PutLogEvents for its own stream ARNs. Retain the pre-rollout settings
   for rollback. Do not attach an account-wide logging policy. Verify the
   marker of each approved canary from its real staging service/role, the
   stream in CloudWatch, and the correlated X-Ray ID if applicable.
5. Validate the exact image and task definition before traffic. From each web
   replica use disposable Admin and Airflow Viewer fixtures on a protected
   route: every native tool opens, its applicable charts/workers/queries are
   genuine, document/assets render, mobile and desktop load correctly, signed
   out and non-superuser staff are denied, Viewer edits/triggers are rejected,
   and no auth secrets are logged. Remove fixtures, confirm the 20 workflows
   remain paused and Celery Beat stays off. AWS IAM console links are separate
   from the app; verify their targets and actual staging AWS data, not an
   unauthenticated AWS login as evidence of a functional integration.
6. Use the regular ECS blue-green/pause hook/CloudWatch rollback gate. Verify
   both deployed replicas and rollback eligibility. A standalone native
   console canary, Nginx fixture, or one passing log line is not production
   readiness. Do not promote to production based on this checklist.
