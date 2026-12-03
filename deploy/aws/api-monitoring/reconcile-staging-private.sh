#!/usr/bin/env bash
# Reconcile only the private CMS gateway on ECS web tasks on this host.
set -euo pipefail
root=/opt/amaris-staging/private-api-cloudwatch
collector=amaris-staging-private-api-log-forwarder
group=/amaris/mathematics-academy/staging
read -r image < "$root/image"
read -r instance < "$root/instance"
[[ "$image" =~ ^public\.ecr\.aws/aws-observability/aws-for-fluent-bit@sha256:[a-f0-9]{64}$ ]]
[[ "$instance" =~ ^i-[0-9a-f]{17}$ ]]
exec 9>"$root/lock"
flock -x 9

config=/etc/nginx/conf.d/default.conf
fragment=/etc/nginx/conf.d/00-amaris-private-api-logs.conf
backup=/tmp/amaris-private-api-nginx-original.conf
tasks="$(docker ps --no-trunc -q \
  --filter label=com.amazonaws.ecs.container-name=cms \
  --filter label=com.amazonaws.ecs.task-definition-family=amaris-ecs-staging-alb-web | sort)"
if [[ "${1:-reconcile}" == rollback ]]; then
  for task in $tasks; do
    docker exec "$task" sh -ec '
      if [ -f "$2" ]; then
        cp "$2" "$1"
        rm -f "$3" "$2"
        nginx -t && nginx -s reload
      fi
    ' sh "$config" "$backup" "$fragment"
  done
  docker rm -f "$collector" >/dev/null 2>&1 || true
  rm -f "$root/active-tasks"
  exit 0
fi

if [[ "$tasks" != "$(cat "$root/active-tasks" 2>/dev/null || true)" ]] ||
  [[ -n "$tasks" && "$(docker inspect --format '{{.State.Running}}' "$collector" 2>/dev/null || true)" != true ]]; then
  mounts=()
  for task in $tasks; do
    [[ "$task" =~ ^[0-9a-f]{64}$ ]]
    log="$(docker inspect --format '{{.LogPath}}' "$task")"
    [[ "$log" == "/var/lib/docker/containers/$task/$task-json.log" ]]
    mounts+=(--mount "type=bind,src=$(dirname "$log"),dst=/sources/$task,readonly")
  done
  docker rm -f "$collector" >/dev/null 2>&1 || true
  if [[ -n "$tasks" ]]; then
    docker run -d --name "$collector" --restart unless-stopped --network host \
      --memory 96m --cpus 0.15 --cap-drop ALL --security-opt no-new-privileges \
      --log-driver json-file --log-opt max-size=2m --log-opt max-file=2 \
      --mount "type=bind,src=$root/fluent-bit.conf,dst=/fluent-bit/etc/fluent-bit.conf,readonly" \
      --mount "type=bind,src=$root,dst=/state" "${mounts[@]}" "$image" >/dev/null
    sleep 3
    [[ "$(docker inspect --format '{{.State.Running}}' "$collector")" == true ]]
  fi
  printf '%s\n' "$tasks" > "$root/active-tasks"
fi

for task in $tasks; do
  if docker exec "$task" grep -Fq 'if=$amaris_private_api_component' "$config"; then
    continue
  fi
  docker exec -i "$task" sh -ec 'cat > "$1"' sh "$fragment" < "$root/nginx.conf"
  docker exec "$task" sh -ec '
    config="$1"; backup="$2"; fragment="$3"
    if [ "$(grep -cF "access_log off;" "$config")" -ne 1 ]; then
      rm -f "$fragment"
      printf "Could not identify the private ECS gateway access log directive.\n" >&2
      exit 1
    fi
    cp "$config" "$backup"
    sed "s@access_log off;@access_log /dev/stdout amaris_api if=\\\$amaris_private_api_component;@" "$backup" > "$config"
    if ! nginx -t || ! nginx -s reload; then
      cp "$backup" "$config"
      rm -f "$backup" "$fragment"
      exit 1
    fi
  ' sh "$config" "$backup" "$fragment"
done

