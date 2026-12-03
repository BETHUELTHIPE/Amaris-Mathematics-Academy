#!/usr/bin/env bash
set -euo pipefail
root=/opt/amaris-staging/private-consoles
monitor=10.86.0.202
gateway=10.86.0.38
address="$1"
[[ "$address" == "$gateway" || "$address" == "$monitor" ]]
ip -4 addr show | grep -F " $address/" >/dev/null
install -d -m 0755 "$root"
printf '%s' "$RELAY_B64" | base64 -d > "$root/django-metrics-relay.py"
chmod 644 "$root/django-metrics-relay.py"
cat > /etc/systemd/system/amaris-private-django-metrics.service <<UNIT
[Unit]
Description=Private Amaris staging Django metrics relay
After=network-online.target docker.service
Requires=docker.service

[Service]
ExecStart=/usr/bin/python3 $root/django-metrics-relay.py $address $monitor
Restart=on-failure
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now amaris-private-django-metrics.service
mapfile -t routes < <(curl --fail --silent --retry 4 --retry-connrefused --max-time 10 "http://$address:9818/targets" | jq -er '.[].labels.__metrics_path__')
[[ "${#routes[@]}" -ge 1 ]]
curl --fail --silent --max-time 10 "http://$address:9818${routes[0]}" > "$root/metrics-check"
grep -m1 '^django_http_' "$root/metrics-check" >/dev/null
rm "$root/metrics-check"
echo 'PASS: private Django metrics served from the existing ECS host.'
[[ "$address" == "$monitor" ]] || exit 0

if [[ "$(free -m | awk '/^Mem:/{print $7}')" -lt 675 ]] && ! docker inspect amaris-private-grafana >/dev/null 2>&1; then
  echo 'The monitoring host does not have the measured free memory to start all consoles.' >&2
  exit 1
fi
[[ "$GRAFANA_IMAGE" =~ ^grafana/grafana@sha256:[a-f0-9]{64}$ ]]
[[ "$PROMETHEUS_IMAGE" =~ ^prom/prometheus@sha256:[a-f0-9]{64}$ ]]
[[ "$(curl -fsS --max-time 10 "http://$gateway:9818/targets" | jq length)" -ge 1 ]]
install -d -m 0700 "$root/flower" "$root/grafana-secret"
install -d -m 0755 -o 472 -g 472 "$root/grafana-data"
install -d -m 0755 -o 65534 -g 65534 "$root/prometheus-data" "$root/prometheus-secret"
install -d -m 0755 "$root/dashboards" "$root/grafana-provisioning/dashboards" "$root/grafana-provisioning/datasources"
umask 077
if [[ ! -s "$root/grafana-secret/password" ]]; then
  openssl rand -hex 32 > "$root/grafana-secret/password"
  chown 472:472 "$root/grafana-secret/password"
fi
secret="$(aws ssm get-parameter --name /amaris/staging/monitoring/flower-basic-auth --with-decryption \
  --region eu-north-1 --query Parameter.Value --output text)"
[[ "$secret" =~ ^amaris:[a-f0-9]{64}$ ]]
printf 'FLOWER_BASIC_AUTH=%s\n' "$secret" > "$root/flower/runtime.env"
printf 'amaris' > "$root/prometheus-secret/username"
printf '%s' "${secret#*:}" > "$root/prometheus-secret/password"
chown 65534:65534 "$root/prometheus-secret/"{username,password}

backend="$(docker ps -q --filter label=com.amazonaws.ecs.container-name=backend --filter label=com.amazonaws.ecs.task-definition-family=amaris-ecs-staging-alb-web)"
[[ "$backend" =~ ^[0-9a-f]{12,64}$ ]]
backend_image="$(docker inspect --format '{{.Config.Image}}' "$backend")"
[[ "$backend_image" =~ ^110156539003\.dkr\.ecr\.eu-north-1\.amazonaws\.com/amaris-staging-frontend@sha256:[a-f0-9]{64}$ ]]
docker exec -i "$backend" python - <<'PY' >> "$root/flower/runtime.env"
import os
import socket
from ipaddress import ip_address, ip_network
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, urlencode, urlunsplit

values = dict(part.split(b"=", 1) for part in Path("/proc/1/environ").read_bytes().split(b"\0") if b"=" in part)
uri = urlsplit(os.fsdecode(values[b"CELERY_BROKER_URL"]))
assert uri.scheme == "rediss" and uri.hostname and uri.port in (None, 6379)
addresses = {info[4][0] for info in socket.getaddrinfo(uri.hostname, uri.port or 6379, socket.AF_INET)}
assert addresses and all(ip_address(address) in ip_network("10.86.0.0/16") for address in addresses)
print("Private broker addresses: " + ", ".join(sorted(addresses)), file=__import__("sys").stderr)
query = parse_qs(uri.query)
query["ssl_cert_reqs"] = ["required"]
query["ssl_ca_certs"] = ["/run/amaris-value-ca.crt"]
print("CELERY_BROKER_URL=" + urlunsplit(uri._replace(query=urlencode(query, doseq=True))))
PY
docker exec -i "$backend" python - <<'PY' > "$root/flower/valkey-ca.crt"
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

values = dict(part.split(b"=", 1) for part in Path("/proc/1/environ").read_bytes().split(b"\0") if b"=" in part)
query = parse_qs(urlsplit(values[b"CELERY_BROKER_URL"].decode()).query)
path = query.get("ssl_ca_certs", ["/etc/ssl/certs/ca-certificates.crt"])[0]
certificate = Path(path).read_text()
assert "-----BEGIN CERTIFICATE-----" in certificate and "PRIVATE KEY" not in certificate
print(certificate, end="")
PY
chmod 644 "$root/flower/valkey-ca.crt"
unset secret
umask 022

cat > "$root/prometheus.yml" <<YAML
global:
  scrape_interval: 25s
  scrape_timeout: 8s

scrape_configs:
  - job_name: django
    http_sd_configs:
      - url: http://$gateway:9818/targets
        refresh_interval: 15s
      - url: http://$monitor:9818/targets
        refresh_interval: 15s
    sample_limit: 50000
  - job_name: flower
    metrics_path: /admin/monitoring/flower/metrics
    basic_auth:
      username_file: /etc/prometheus/flower/username
      password_file: /etc/prometheus/flower/password
    static_configs:
      - targets: ["$monitor:5555"]
  - job_name: prometheus
    metrics_path: /admin/monitoring/prometheus/metrics
    static_configs:
      - targets: ["$monitor:9090"]
YAML
cat > "$root/grafana-provisioning/datasources/amaris.yml" <<YAML
apiVersion: 1
datasources:
  - name: Amaris staging Prometheus
    uid: amaris-prometheus
    type: prometheus
    access: proxy
    url: http://$monitor:9090/admin/monitoring/prometheus/
    isDefault: true
    editable: false
YAML
cat > "$root/grafana-provisioning/dashboards/amaris.yml" <<'YAML'
apiVersion: 1
providers:
  - name: Amaris staging
    type: file
    updateIntervalSeconds: 60
    allowUiUpdates: false
    options:
      path: /var/lib/grafana/dashboards
YAML
printf '%s' "$DASHBOARD_B64" | base64 -d > "$root/dashboards/amaris-staging.json"

docker pull "$GRAFANA_IMAGE" >/dev/null
docker pull "$PROMETHEUS_IMAGE" >/dev/null
common=(--detach --restart unless-stopped --network host --cap-drop ALL --security-opt no-new-privileges \
  --log-driver json-file --log-opt max-size=3m --log-opt max-file=2)
start_container() {
  local name="$1"
  shift
  if docker inspect "$name" >/dev/null 2>&1; then
    [[ "$(docker inspect --format '{{.State.Running}}' "$name")" == true ]] || docker start "$name" >/dev/null
    return
  fi
  docker run --name "$name" "${common[@]}" "$@" >/dev/null
}
start_container amaris-private-flower --memory 155m --cpus 0.20 \
  --env-file "$root/flower/runtime.env" -e SERVICE_ROLE=flower -e AMARIS_OTEL_ENABLED=false \
  -e DJANGO_DEBUG=true -e SUPABASE_DATABASE_REQUIRED=false \
  --mount "type=bind,src=$root/flower/valkey-ca.crt,dst=/run/amaris-value-ca.crt,readonly" \
  "$backend_image" celery -A amaris_cms flower --address="$monitor" --port=5555 \
  --url_prefix=admin/monitoring/flower --max_tasks=1000 --persistent=false
start_container amaris-private-prometheus --memory 170m --cpus 0.25 \
  -e GOMEMLIMIT=120MiB --mount "type=bind,src=$root/prometheus.yml,dst=/etc/prometheus/prometheus.yml,readonly" \
  --mount "type=bind,src=$root/prometheus-secret,dst=/etc/prometheus/flower,readonly" \
  --mount "type=bind,src=$root/prometheus-data,dst=/prometheus" "$PROMETHEUS_IMAGE" \
  --config.file=/etc/prometheus/prometheus.yml --storage.tsdb.path=/prometheus \
  --storage.tsdb.retention.time=7d --storage.tsdb.retention.size=384MB \
  --web.listen-address="$monitor:9090" --web.external-url=https://16.171.164.5/admin/monitoring/prometheus/
if docker inspect amaris-private-grafana >/dev/null 2>&1 &&
  [[ "$(docker inspect --format '{{index .Config.Labels "org.amaris.monitoring.revision"}}' amaris-private-grafana)" != grafana-2 ]]; then
  docker rm -f amaris-private-grafana >/dev/null
fi
start_container amaris-private-grafana --memory 280m --cpus 0.60 --label org.amaris.monitoring.revision=grafana-2 \
  -e GF_PLUGINS_PREINSTALL_DISABLED=true -e GF_PLUGINS_PREINSTALL_AUTO_UPDATE=false \
  -e GF_ANALYTICS_CHECK_FOR_UPDATES=false -e GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES=false \
  -e GOMEMLIMIT=220MiB -e "GF_SERVER_HTTP_ADDR=$monitor" \
  -e GF_SERVER_ROOT_URL=https://16.171.164.5/admin/monitoring/grafana/ \
  -e GF_SERVER_SERVE_FROM_SUB_PATH=true -e GF_AUTH_ANONYMOUS_ENABLED=true -e GF_AUTH_ANONYMOUS_ORG_ROLE=Viewer \
  -e GF_AUTH_DISABLE_LOGIN_FORM=true -e GF_USERS_ALLOW_SIGN_UP=false -e GF_ANALYTICS_REPORTING_ENABLED=false \
  -e GF_PLUGINS_PLUGIN_ADMIN_ENABLED=false -e GF_SNAPSHOTS_EXTERNAL_ENABLED=false -e GF_SECURITY_COOKIE_SECURE=true \
  -e GF_SECURITY_ADMIN_PASSWORD__FILE=/run/amaris-grafana-password \
  --mount "type=bind,src=$root/grafana-secret/password,dst=/run/amaris-grafana-password,readonly" \
  --mount "type=bind,src=$root/grafana-data,dst=/var/lib/grafana" \
  --mount "type=bind,src=$root/grafana-provisioning,dst=/etc/grafana/provisioning,readonly" \
  --mount "type=bind,src=$root/dashboards,dst=/var/lib/grafana/dashboards,readonly" "$GRAFANA_IMAGE"

if ! curl --silent --show-error --fail --retry 24 --retry-connrefused --retry-delay 2 --max-time 6 \
  "http://$monitor:3000/admin/monitoring/grafana/api/health" | jq -e '.database=="ok"' >/dev/null; then
  docker logs --tail 45 amaris-private-grafana 2>&1 |
    grep -Eiv 'password|token|secret|cookie|credential|api.key' >&2 || true
  exit 1
fi
curl --silent --show-error --fail --retry 12 --retry-connrefused --retry-delay 2 --max-time 6 \
  "http://$monitor:9090/admin/monitoring/prometheus/-/ready" >/dev/null
echo 'PASS: Grafana and Prometheus are listening privately on the existing monitoring host.'

