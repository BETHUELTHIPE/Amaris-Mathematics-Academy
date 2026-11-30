# Private Prometheus and Grafana on an existing Docker host

Prometheus and Grafana run on an existing Docker host. The services use a private bridge network, persistent volumes, and ports bound to `127.0.0.1`. Grafana requires authentication and uses a Compose secret for the initial password.

## Start on the selected host

Use Docker Engine 28 or newer with Docker Compose. Earlier Engine versions have a known localhost port-publishing isolation issue. Choose an always-on host with spare CPU, RAM and disk; capacity must be measured against actual metrics volume. This directory is independent of `backend/docker-compose.yml`, so starting it does not start application workers or migrations.

From the repository root:

```sh
cd monitoring/self-hosted
umask 077
mkdir -p .secrets
# Generate once. Keep the existing file on subsequent deploys.
test -s .secrets/grafana_admin_password || openssl rand -hex 32 > .secrets/grafana_admin_password
chmod 700 .secrets
# Compose mounts this file into the unprivileged Grafana container.
chmod 444 .secrets/grafana_admin_password
docker compose config --quiet
docker compose up -d --wait
```

On a remote host, access both services through an SSH tunnel from your own computer:

```sh
ssh -N -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 USER@HOST
```

Open `http://localhost:3000` for Grafana and `http://localhost:9090` for Prometheus. Grafana's username is `amaris-admin`; retrieve its generated password securely on the host. Do not paste secrets into chat, GitHub, or deployment logs. For a Docker host on your own computer, no SSH tunnel is required. Do not publish these ports on `0.0.0.0` as a shortcut.

## Verification and production integration

Run `docker compose ps`, inspect `http://localhost:9090/-/ready`, and confirm the `prometheus` target is UP. In Grafana Explore, query `up{job="prometheus"}` using the provisioned Amaris Prometheus datasource. A value of 1 verifies only this collector, not the application's monitoring integration.

Prometheus initially scrapes itself. Use CloudWatch for live ECS infrastructure and alarms. Add ECS application or worker metrics only through an authenticated private path. The Django superuser proxy can use the private Grafana and Prometheus origins once the ECS task can reach them.

Reusable Supabase reporting SQL and Grafana business dashboards are in `grafana/`. Use a restricted read-only reporting role.

## Data and operations

Prometheus retains seven days with a 1 GB block-retention limit; the WAL and head can require additional disk. Grafana uses its persistent local SQLite database for this single-instance installation. Back up both volumes and monitor host disk usage before relying on historical data. `docker compose down` preserves volumes; `docker compose down --volumes` deletes them. Changing the initial password file does not rotate an existing Grafana database password; use Grafana's supported password-reset procedure.

References: [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/) and [Grafana Docker configuration](https://grafana.com/docs/grafana/latest/setup-grafana/configure-docker/).
