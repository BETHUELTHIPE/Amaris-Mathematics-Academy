# Monitoring on staging

Admins open everything from **/admin/monitoring/**. Each card there says whether the tool has real, current data, not
only whether it answers.

| Tool | What it shows |
| --- | --- |
| Grafana | Charts of website traffic, crashes, speed, background jobs and PayFast notifications |
| Prometheus | The measurements behind the charts, and the alert rules in `config/rules.yml` |
| Flower | Background jobs as they run |
| Task history | Every background job, kept in a database |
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
