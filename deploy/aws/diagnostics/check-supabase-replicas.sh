#!/usr/bin/env bash
set -euo pipefail
cluster=amaris-ecs-staging
service=amaris-web-staging-stateless
tasks="$(aws ecs list-tasks --cluster "$cluster" --service-name "$service" --desired-status RUNNING --query taskArns --output json)"
mapfile -t arns < <(jq -r '.[]' <<< "$tasks")
printf 'Running tasks for %s: %s\n' "$service" "${#arns[@]}"
if (( ${#arns[@]} == 0 )); then
  echo 'Storage roundtrip blocked: the staging web service has no running tasks.' >&2
  exit 1
fi
nodes=()
ids=()
for arn in "${arns[@]}"; do
  task="$(aws ecs describe-tasks --cluster "$cluster" --tasks "$arn" --query 'tasks[0]' --output json)"
  if ! jq -e '.healthStatus=="HEALTHY" and .lastStatus=="RUNNING" and .group=="service:amaris-web-staging-stateless"' <<< "$task" >/dev/null; then
    jq -c '{healthStatus,lastStatus,group}' <<< "$task"
    continue
  fi
  instance="$(aws ecs describe-container-instances --cluster "$cluster" --container-instances "$(jq -r .containerInstanceArn <<< "$task")" --query 'containerInstances[0].ec2InstanceId' --output text)"
  nodes+=("$instance")
  ids+=("${arn##*/}")
done
if (( ${#ids[@]} == 0 )); then
  echo 'Storage roundtrip blocked: the staging web service has no healthy running tasks.' >&2
  exit 1
fi
nonce="$(python -c 'import uuid;print(uuid.uuid4().hex)')"
probe() {
  bash deploy/aws/ecs/run-on-host.sh "${nodes[$1]}" deploy/aws/diagnostics/supabase-retention.sh "${ids[$1]}" "$2" "$nonce"
}
cleanup() {
  code=$?
  trap - EXIT
  if ! probe 0 clean; then
    if (( ${#ids[@]} < 2 )) || ! probe 1 clean; then exit 1; fi
  fi
  exit "$code"
}
trap cleanup EXIT
probe 0 write
if (( ${#ids[@]} > 1 )); then
  probe 1 verify
  echo 'A second healthy ECS replica read the files created by the first.'
else
  probe 0 verify
  echo 'The only healthy ECS replica verified the private storage roundtrip.'
fi
