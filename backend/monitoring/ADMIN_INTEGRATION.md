# Amaris monitoring inside Django Admin

How staging is set up: `monitoring/staging/README.md`.

Django Admin entry: **/admin/monitoring/**. Only active Django superusers can see or proxy dashboards. No direct public dashboard port should be published.

## Connecting private monitoring services (AWS ECS)

Run Flower, Prometheus and Grafana as private services reachable only from the Django web task (for example in the same private subnets/security group, with no public listener). Then set these non-secret environment variables in the web task definition, using the services' internal DNS names:

```text
MONITORING_CONSOLE_ENABLED=true
MONITORING_FLOWER_URL=http://<private-flower-host>:5555
MONITORING_GRAFANA_URL=http://<private-grafana-host>:3000
MONITORING_PROMETHEUS_URL=http://<private-prometheus-host>:9090
```

Leave a variable empty until the real private service exists; its Django Admin tile then shows **unconfigured**, not fictitious status. Never point these at public URLs. Verify the status tiles using a real Django superuser session, then test that staff and student accounts are forbidden.

### Docker-hosted full stack (when a Docker host exists)

`backend/docker-compose.yml` already includes **Grafana, Prometheus, Flower and cAdvisor**. Django's `web` service can reach the private Docker monitoring network. No monitoring service exposes a public dashboard port. The Docker configuration uses these internal base URLs:

```text
MONITORING_CONSOLE_ENABLED=true
MONITORING_GRAFANA_URL=http://grafana:3000
MONITORING_PROMETHEUS_URL=http://prometheus:9090
MONITORING_FLOWER_URL=http://flower:5555
```

Flower's internal basic-auth secret is in `flower_basic_auth` (username:password). Set `MONITORING_FLOWER_BASIC_AUTH` on the Django web service with the **same secret** through secure environment configuration, never commit it. Keep the Django admin HTTPS browser origin in the Docker compose environment:

```text
MONITORING_GRAFANA_BROWSER_URL=https://your-django-admin-host/admin/monitoring/grafana/
MONITORING_PROMETHEUS_BROWSER_URL=https://your-django-admin-host/admin/monitoring/prometheus/
```

The Docker profile's Grafana is internal-only with anonymous **Viewer** mode for the authenticated Django proxy. Its write/admin functions remain protected; proxy permits only GET. Docker Compose does not automatically install or run anything in a deployed environment.

### Validation before calling the integration complete

1. Superuser sees the monitoring page; staff and students get denied.
2. Real service HTTP health probes show reachability per tool; errors show unavailable or degraded.
3. Prometheus's `up` targets for Django, Flower and itself must be 1 when the server exists.
4. Grafana datasource/graphs must show real Prometheus samples, not placeholders.
5. Flower needs real active Celery workers; a reachable console by itself does not prove the workers are operating.
6. On a Docker host, cAdvisor measures that host's actual containers. **It does not measure managed (ECS/Fargate) host resources.**
7. Avoid putting session identifiers, emails, payment references or student data in monitoring labels.

Avoid provisioning paid monitoring services or disks without explicit budget approval.
