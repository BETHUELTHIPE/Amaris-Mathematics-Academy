#!/usr/bin/env bash
set -euo pipefail
export AWS_REGION=eu-north-1 AWS_DEFAULT_REGION=eu-north-1 AWS_PAGER=''
cluster=amaris-ecs-staging
service=amaris-web-staging-stateless
[[ "$(aws sts get-caller-identity --query Account --output text)" == 110156539003 ]]
state="$(aws ecs describe-services --cluster "$cluster" --services "$service" --query 'services[0]' --output json)"
jq '{status,desiredCount,runningCount,pendingCount,deployments:[.deployments[]?|{status,rolloutState}],targetGroups:(.loadBalancers|length)}' <<< "$state"
jq -e '.status=="ACTIVE" and .desiredCount==2 and .runningCount==2 and .pendingCount==0 and
  (.deployments|length)==1 and .deployments[0].status=="PRIMARY" and
  ((.deployments[0].rolloutState // "COMPLETED")=="COMPLETED") and (.loadBalancers|length)==1' \
  <<< "$state" >/dev/null || { echo 'Staging service is not stable at two replicas.' >&2; exit 1; }
rev="$(jq -er .taskDefinition <<< "$state")"
groups="$(jq -er '.loadBalancers[0] | [.targetGroupArn,.advancedConfiguration.alternateTargetGroupArn] |
  map(select(type == "string")) | unique[]' <<< "$state")"
mapfile -t tasks < <(aws ecs list-tasks --cluster "$cluster" --service-name "$service" --desired-status RUNNING --query taskArns --output json | jq -r '.[]')
[[ "${#tasks[@]}" == 2 ]] || { echo 'ECS did not return two running tasks.' >&2; exit 1; }
live="$(aws ecs describe-tasks --cluster "$cluster" --tasks "${tasks[@]}" --output json)"
jq '{tasks:[.tasks[]|{lastStatus,healthStatus}],hosts:([.tasks[].containerInstanceArn]|unique|length)}' <<< "$live"
jq -e --arg r "$rev" '(.tasks|length)==2 and all(.tasks[];.taskDefinitionArn==$r and .lastStatus=="RUNNING" and .healthStatus=="HEALTHY") and ([.tasks[].containerInstanceArn]|unique|length)==2' \
  <<< "$live" >/dev/null || { echo 'Both healthy tasks must run the active revision on separate hosts.' >&2; exit 1; }
ips="$(jq -c '[.tasks[].attachments[]|select(.type=="ElasticNetworkInterface")|.details[]|select(.name=="privateIPv4Address")|.value]|unique' <<< "$live")"
jq -e 'length == 2' <<< "$ips" >/dev/null
verify_targets() {
  local healthy target health
  while IFS= read -r target; do
    [[ "$target" == arn:aws:elasticloadbalancing:eu-north-1:110156539003:targetgroup/* ]] || return 1
    health="$(aws elbv2 describe-target-health --target-group-arn "$target" --output json)" || return 1
    healthy="$(jq -c '[.TargetHealthDescriptions[]|select(.TargetHealth.State=="healthy")|.Target.Id]|unique' <<< "$health")"
    if [[ "$healthy" == "$ips" ]]; then
      return 0
    fi
  done <<< "$groups"
  echo 'No configured target group has both running task IPs healthy.' >&2
  return 1
}
verify_targets
ready="$(curl -fSs --max-time 15 https://16.171.164.5/health/ready/)"
jq -e '.status == "ready"' <<< "$ready" >/dev/null || { echo 'Public readiness response did not report ready.' >&2; exit 1; }
echo 'Preflight PASS: two healthy tasks on distinct EC2 hosts and both matching ALB targets.'
if [[ "${1:-}" == --check-only ]]; then
  echo "Staging task definition: $rev"
  exit 0
fi
docker run --rm -v "$PWD/deploy/aws/blue-green:/tests:ro" grafana/k6:0.54.0 run /tests/staging-smoke.js
aws ecs describe-services --cluster "$cluster" --services "$service" --output json | jq -e '.services[0]|.runningCount==2 and .pendingCount==0 and .deployments[0].rolloutState=="COMPLETED"' >/dev/null
verify_targets
echo 'PASS: bounded 20-VU read-only k6 smoke and two healthy targets after load. Not a production capacity certification or per-target traffic distribution proof.'
