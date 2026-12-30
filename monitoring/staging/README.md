# Monitoring on staging

Admins open everything from **/admin/monitoring/**. Each card there says whether the tool has real, current data, not
only whether it answers.

| Tool | What it shows |
| --- | --- |
| Grafana | Charts of website traffic, crashes, speed, background jobs and PayFast notifications |
| Prometheus | The measurements behind the charts, and the alert rules in `config/rules.yml` |
| Flower | Background jobs as they run: the newest 5,000, about three hours |
| Task history | Every background job, kept in a database |
| Live activity | What students, tutors and staff are doing now, with charts, and every student by name with what they do now and did before. Super admins only. Part of the website, refreshed every 10 seconds. Names and contact details are never sent to Airflow, the measurements or the logs |
| Airflow | A check of every student and tutor workflow, step by step, every quarter hour |
| CloudWatch alarms | The only part that sends e-mail |

`config/` holds the settings of Grafana, Prometheus, Flower and `discovery.py`, which finds the website copies after
each release. The four run in one ECS service, `amaris-staging-private-native-monitors-v1`.

To change them, merge the change, then run the **AWS staging monitoring** workflow from `main`. `check` shows what
differs and changes nothing. `apply` updates the CloudWatch alarms, then the tools. It puts the previous tools back if
the new ones do not measure both website copies and the job worker.

Notes:

- Website copies are found by their ECS service, never by their task definition name, because releases rename it.
- A page that crashes writes one `page_crashed` line to the website log. The line leaves out the error text, which can
  hold personal details.
- The website trusts the monitoring databases through `backend/amaris_cms/rds-eu-north-1-ca.crt`, Amazon's public
  certificates for this region.

## Airflow

Airflow runs in the ECS service `amaris-staging-airflow-private-relay`, one task with three containers:

- `airflow` runs the 20 student and tutor checks and shows them. It starts them itself, and deletes step logs after 3
  days and old runs after 14.
- `feeder` is the website's own image. At the start of every quarter hour it counts how far students and tutors are in
  each workflow. It writes counts only, never names, and cannot change the database. Airflow reads that file three
  minutes later.
- `relay` lets the website in, and nobody else. It waits for `airflow`, because it must trust the certificate made at
  this start.

When Airflow starts, it first runs the newest round it missed. If no counts were taken for that round, its steps are
skipped, not failed. A round that comes due while Airflow is on fails when its counts are missing.

Super admins open it from the admin. They need no second sign-in and can only look: the relay refuses every change.

To change Airflow or its checks, merge the change, then run the **AWS staging Airflow** workflow from `main`. `check`
shows what differs. `apply` builds and starts the new version, then waits until all 20 checks pass in one quarter hour,
which takes up to half an hour. It puts the old version back if they do not. If the change needs a new version of the
website, release the website first, because the feeder uses the image the website runs.
