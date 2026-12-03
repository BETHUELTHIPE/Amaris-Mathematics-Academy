#!/usr/bin/env bash
# Run on the existing staging HTTPS gateway through AWS Systems Manager.
set -euo pipefail
root=/opt/amaris-staging/api-cloudwatch
conf=/opt/amaris-staging/nginx/default.conf
maps=/opt/amaris-staging/nginx/00-amaris-api-logs.conf
collector=amaris-staging-api-log-forwarder
target=/amaris/mathematics-academy/staging
stream=api/staging-gateway
command="${1:-install}"
exec 9>/run/amaris-alb-gateway.lock
flock -x 9
install -d -m 0700 "$root"

if [[ "$command" == rollback ]]; then
  if [[ -f "$root/previous.conf" ]]; then
    cp -p "$root/previous.conf" "$conf"
    rm -f "$maps"
    docker exec amaris-gateway nginx -t
    docker exec amaris-gateway nginx -s reload
    rm -f "$root/previous.conf"
  fi
  docker rm -f "$collector" >/dev/null 2>&1 || true
  exit 0
fi
[[ "$command" == install ]]
[[ "$FLUENT_BIT_IMAGE" =~ ^public\.ecr\.aws/aws-observability/aws-for-fluent-bit@sha256:[a-f0-9]{64}$ ]]
grep -Fq 'X-Amaris-Network public-alb' "$conf"
log="$(docker inspect --format '{{.LogPath}}' amaris-gateway)"
[[ "$log" =~ ^/var/lib/docker/containers/[a-f0-9]{64}/[a-f0-9]{64}-json\.log$ ]]

if [[ -f "$root/previous.conf" ]] && grep -Fq 'amaris_api if=$amaris_api_component' "$conf"; then
  [[ "$(docker inspect --format '{{.State.Running}}' "$collector")" == true ]] && exit 0
  echo 'Existing gateway telemetry is incomplete. Restore it before retrying.' >&2
  exit 1
fi
[[ ! -e "$maps" && ! -e "$root/previous.conf" ]]
! docker inspect "$collector" >/dev/null 2>&1

# Prove the existing gateway role can write to the exact CloudWatch stream.
if ! aws logs create-log-stream --region eu-north-1 --log-group-name "$target" --log-stream-name "$stream" 2>"$root/aws-error"; then
  if ! grep -Fq ResourceAlreadyExistsException "$root/aws-error"; then
    cat "$root/aws-error" >&2
    exit 1
  fi
fi
event="$(jq -nc --argjson time "$(date +%s%3N)" '[{timestamp:$time,message:"Amaris staging API log transport preflight"}]')"
aws logs put-log-events --region eu-north-1 --log-group-name "$target" --log-stream-name "$stream" --log-events "$event" >/dev/null

cat > "$root/fluent-bit.conf" <<CONFIG
[SERVICE]
    Flush 2
    Log_Level warn
    Parsers_File /fluent-bit/etc/parsers.conf
    storage.path /state/buffers

[INPUT]
    Name tail
    Tag amaris.staging.api
    Path /gateway/$(basename "$log")
    Parser docker
    DB /state/gateway.db
    Read_from_Head false
    Skip_Long_Lines true
    storage.type filesystem

[FILTER]
    Name grep
    Match amaris.staging.api
    Regex log ^\{"event":"amaris_api_request",

[OUTPUT]
    Name cloudwatch_logs
    Match amaris.staging.api
    region eu-north-1
    log_group_name $target
    log_stream_name $stream
    log_key log
    auto_create_group false
    storage.total_limit_size 32M
CONFIG

restore_on_error() {
  if [[ -f "$root/previous.conf" ]]; then
    cp -p "$root/previous.conf" "$conf"
    rm -f "$maps" "$root/previous.conf"
    docker exec amaris-gateway nginx -t >/dev/null 2>&1 && docker exec amaris-gateway nginx -s reload >/dev/null 2>&1 || true
  fi
  docker rm -f "$collector" >/dev/null 2>&1 || true
}
trap restore_on_error ERR
docker pull "$FLUENT_BIT_IMAGE" >/dev/null
docker run --detach --name "$collector" --restart unless-stopped --network host \
  --memory 128m --cpus 0.20 --cap-drop ALL --security-opt no-new-privileges \
  --log-driver json-file --log-opt max-size=2m --log-opt max-file=2 \
  --mount "type=bind,src=$(dirname "$log"),dst=/gateway,readonly" \
  --mount "type=bind,src=$root/fluent-bit.conf,dst=/fluent-bit/etc/fluent-bit.conf,readonly" \
  --mount "type=bind,src=$root,dst=/state" "$FLUENT_BIT_IMAGE" >/dev/null
sleep 4
[[ "$(docker inspect --format '{{.State.Running}}' "$collector")" == true ]]

cp -p "$conf" "$root/previous.conf"
printf '%s' "$API_NGINX_BASE64" | base64 -d > "$maps"
chmod 644 "$maps"
python3 - "$conf" <<'PYTHON'
from pathlib import Path
import sys
path = Path(sys.argv[1])
old = path.read_text()
marker = "listen 443 ssl default_server;"
assert old.count(marker) == 1
start = old.index(marker)
end = old.index("location ", start)
header = old[start:end]
assert header.count("access_log off;") == 1
header = header.replace("access_log off;", "access_log /dev/stdout amaris_api if=$amaris_api_component;")
path.write_text(old[:start] + header + old[end:])
PYTHON
docker exec amaris-gateway nginx -t
docker exec amaris-gateway nginx -s reload
curl -fsS --max-time 12 -o /dev/null --resolve 16.171.164.5:443:127.0.0.1 https://16.171.164.5/health/ready
echo 'PASS: the live staging gateway reloaded with API telemetry and still serves HTTPS.'
