#!/usr/bin/env bash
set -euo pipefail
export AWS_PAGER=
cluster=amaris-ecs-staging
service=amaris-web-staging-stateless
account=110156539003
registry="$account.dkr.ecr.eu-north-1.amazonaws.com"
repo=amaris-staging-frontend
baseline="sha256:ed26fbbe92e56f97e75dbcd064605951a731ace3a34145230124c0431fcdd2e6"
[[ "${EXAM_FRONTEND_DIGEST:-}" =~ ^sha256:[0-9a-f]{64}$ ]]
test "${AWS_REGION:-}" = eu-north-1
test "$(aws sts get-caller-identity --query Account --output text)" = "$account"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"; docker logout "$registry" >/dev/null 2>&1 || true' EXIT

fetch_service() {
  aws ecs describe-services --cluster "$cluster" --services "$service" --query 'services[0]' --output json
}
fetch_service >"$tmp/service.json"
jq -e '
  .status == "ACTIVE" and .desiredCount == 2 and .runningCount == 2 and .pendingCount == 0
  and (.deployments|length) == 1
  and .deployments[0].rolloutState == "COMPLETED"
  and .deploymentController.type == "ECS"
  and .deploymentConfiguration.minimumHealthyPercent == 100
  and .deploymentConfiguration.maximumPercent >= 150
' "$tmp/service.json" >/dev/null || { echo "HOLD: staging is not configured for this two-healthy-replica rollout"; exit 1; }
old="$(jq -er .taskDefinition "$tmp/service.json")"
[[ "$old" == *:task-definition/amaris-staging-admin-native-monitoring-full-candidate:8 ]]
aws ecs describe-task-definition --task-definition "$old" --include TAGS >"$tmp/task.json"
test "$(jq -er '.taskDefinition.containerDefinitions[]|select(.name=="frontend").image' "$tmp/task.json")" = "$registry/$repo@$baseline"

# Fail closed if an unrelated sidecar or backend has no immutable image reference.
# Do not move traffic if an exact rollback manifest is missing.
aws ecr get-login-password | docker login --username AWS --password-stdin "$registry" >/dev/null
while read -r image; do
  [[ "$image" =~ @sha256:[0-9a-f]{64}$ ]] || { echo "HOLD: running task contains a mutable image reference"; exit 1; }
  docker manifest inspect "$image" >/dev/null || { echo "HOLD: exact rollback image is unavailable"; exit 1; }
done < <(jq -er '.taskDefinition.containerDefinitions[].image' "$tmp/task.json")
docker manifest inspect "$registry/$repo@$EXAM_FRONTEND_DIGEST" >/dev/null
jq -e '(.loadBalancers|length) > 0' "$tmp/service.json" >/dev/null || { echo "HOLD: no target group to verify"; exit 1; }

all_target_groups_healthy() {
  while read -r group; do
    states="$(aws elbv2 describe-target-health --target-group-arn "$group" --query 'TargetHealthDescriptions[].TargetHealth.State' --output json)" || return 1
    jq -e '[.[] | select(.=="healthy")] | length >= 2' <<<"$states" >/dev/null || return 1
  done < <(jq -er '.loadBalancers[].targetGroupArn' "$tmp/service.json")
}
all_target_groups_healthy || { echo "HOLD: baseline target health is below two"; exit 1; }

# Verify at least one already-active, connected host can place the replacement.
instances="$(aws ecs list-container-instances --cluster "$cluster" --status ACTIVE --query 'containerInstanceArns[]' --output text)"
test -n "$instances"
# The task uses awsvpc/EC2; available memory is a necessary but not sufficient placement gate.
aws ecs describe-container-instances --cluster "$cluster" --container-instances $instances --query 'containerInstances' --output json >"$tmp/hosts.json"
required="$(jq -er '[.taskDefinition.containerDefinitions[] | (.memoryReservation // .memory // 0)]|add' "$tmp/task.json")"
jq -e --argjson required "$required" 'any(.[]; .agentConnected and .status=="ACTIVE" and any(.remainingResources[]; .name=="MEMORY" and .integerValue >= $required))' "$tmp/hosts.json" >/dev/null ||
  { echo "HOLD: no connected existing staging host has room for a replacement"; exit 1; }
jq --arg image "$registry/$repo@$EXAM_FRONTEND_DIGEST" '
  . as $old | .taskDefinition
  | del(.taskDefinitionArn,.revision,.status,.requiresAttributes,.compatibilities,.registeredAt,.registeredBy,.deregisteredAt,.deleteRequestedAt)
  | .containerDefinitions |= map(if .name=="frontend" then .image=$image else . end)
  | if ($old.tags|length)>0 then .tags=$old.tags else . end
' "$tmp/task.json" >"$tmp/new.json"
test "$(fetch_service | jq -er .taskDefinition)" = "$old"
new="$(aws ecs register-task-definition --cli-input-json "file://$tmp/new.json" --query 'taskDefinition.taskDefinitionArn' --output text)"
test "$(fetch_service | jq -er .taskDefinition)" = "$old"
aws ecs update-service --cluster "$cluster" --service "$service" --task-definition "$new" --query 'service.taskDefinition' --output text >/dev/null

if aws ecs wait services-stable --cluster "$cluster" --services "$service" &&
   fetch_service | jq -e --arg new "$new" '.taskDefinition==$new and .runningCount==2 and .pendingCount==0 and (.deployments|length)==1 and .deployments[0].rolloutState=="COMPLETED"' >/dev/null &&
   all_target_groups_healthy; then
  printf 'EXAM_LINKS_STAGING_RELEASE_VERIFIED %s %s\n' "${new##*/}" "$EXAM_FRONTEND_DIGEST"
else
  current="$(fetch_service | jq -er .taskDefinition)"
  if [[ "$current" == "$new" ]]; then
    aws ecs update-service --cluster "$cluster" --service "$service" --task-definition "$old" --query 'service.taskDefinition' --output text >/dev/null
  elif [[ "$current" != "$old" ]]; then
    echo "STOP: staging moved to a different release; escaped automatic rollback"
    exit 1
  fi
  aws ecs wait services-stable --cluster "$cluster" --services "$service"
  fetch_service | jq -e --arg old "$old" '.taskDefinition==$old and .runningCount==2 and .pendingCount==0' >/dev/null
  all_target_groups_healthy
  echo "EXAM_LINKS_RELEASE_ROLLED_BACK"
  exit 1
fi
