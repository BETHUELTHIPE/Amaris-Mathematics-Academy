"""Fail-closed native ECS POST_TEST_TRAFFIC_SHIFT gate, with injected fixture-testable I/O."""
from datetime import datetime, timezone
import ipaddress

STAGE = "POST_TEST_TRAFFIC_SHIFT"
TERMINAL = {"FAILED", "STOPPED", "STOP_REQUESTED", "ROLLBACK_REQUESTED",
            "ROLLBACK_IN_PROGRESS", "ROLLBACK_FAILED", "ROLLBACK_SUCCESSFUL"}


def demand(value, reason):
    if not value:
        raise RuntimeError(reason)


def one(reply, key):
    rows = reply.get(key, [])
    demand(not reply.get("failures") and len(rows) == 1, "Expected one AWS record: " + key)
    return rows[0]


def select(history, before):
    refs = {d["serviceDeploymentArn"] for d in history} - before
    demand(len(refs) <= 1, "Concurrent ECS deployments: no gate action safe")
    return next(iter(refs), None)


def hooks_at_pause(state):
    if state.get("lifecycleStage") != STAGE or state.get("status") != "IN_PROGRESS":
        return []
    return [r for r in state.get("lifecycleHookDetails", [])
            if r.get("targetType") == "PAUSE" and r.get("status") == "AWAITING_ACTION"]


def deployment(ecs, arn):
    row = one(ecs.describe_service_deployments(serviceDeploymentArns=[arn]), "serviceDeployments")
    demand(row.get("serviceDeploymentArn") == arn, "Wrong ECS deployment response")
    return row


def owned_revision(ecs, state, service_arn, cluster_arn, task_definition):
    demand(state.get("serviceArn") == service_arn and state.get("clusterArn") == cluster_arn,
           "Deployment is not for the approved staging service")
    summary = state.get("targetServiceRevision") or {}
    ref = summary.get("arn")
    demand(ref, "Native target service revision is missing")
    rev = one(ecs.describe_service_revisions(serviceRevisionArns=[ref]), "serviceRevisions")
    demand(rev.get("serviceRevisionArn") == ref and rev.get("serviceArn") == service_arn
           and rev.get("clusterArn") == cluster_arn and rev.get("taskDefinition") == task_definition,
           "Native target revision does not own the approved task definition")
    return ref


def ready_revision(state):
    summary = state.get("targetServiceRevision") or {}
    demand(summary.get("requestedTaskCount") == 2 and summary.get("runningTaskCount") == 2
           and summary.get("pendingTaskCount") == 0, "Native target revision does not have two ready tasks")


def owned_task(ecs, task_definition, image):
    row = ecs.describe_task_definition(taskDefinition=task_definition)["taskDefinition"]
    demand(row.get("taskDefinitionArn") == task_definition, "Candidate task definition ARN changed")
    frontend = [c for c in row.get("containerDefinitions", []) if c.get("name") == "frontend"]
    demand(len(frontend) == 1 and frontend[0].get("image") == image,
           "Candidate definition is not the exact digest-pinned frontend image")


def private_ip(task):
    values = [d["value"] for a in task.get("attachments", []) if a.get("type") == "ElasticNetworkInterface"
              and a.get("status") == "ATTACHED" for d in a.get("details", []) if d.get("name") == "privateIPv4Address"]
    demand(len(values) == 1 and ipaddress.IPv4Address(values[0]).is_private,
           "Candidate task does not have one attached private IPv4 address")
    return values[0]


def candidate_tasks(rows, expected_hosts, task_definition, digest):
    green = [r for r in rows if r.get("taskDefinitionArn") == task_definition]
    demand(len(green) == 2 and len(expected_hosts) == 2
           and {r.get("containerInstanceArn") for r in green} == expected_hosts,
           "Expected exactly two candidate tasks on the two original hosts")
    for row in green:
        frontend = [c for c in row.get("containers", []) if c.get("name") == "frontend"]
        demand(row.get("lastStatus") == row.get("desiredStatus") == "RUNNING"
               and row.get("healthStatus") == "HEALTHY"
               and len(frontend) == 1 and frontend[0].get("lastStatus") == "RUNNING"
               and frontend[0].get("healthStatus") in {"HEALTHY", "UNKNOWN"} and frontend[0].get("imageDigest") == digest,
               "Candidate runtime digest/state mismatch")
        demand(row.get("taskArn"), "Missing candidate task ARN")
    ips = {private_ip(row) for row in green}
    demand(len(ips) == 2, "Candidate private IPs are not distinct")
    return green, ips


def rule_group(alb, ref):
    rule = one(alb.describe_rules(RuleArns=[ref]), "Rules")
    demand(rule.get("RuleArn") == ref, "ALB rule readback differs from approved ARN")
    forwards = [a for a in rule.get("Actions", []) if a.get("Type") == "forward"]
    demand(len(forwards) == 1, "Expected one ALB forward action")
    action = forwards[0]
    if action.get("ForwardConfig"):
        groups = [r["TargetGroupArn"] for r in action["ForwardConfig"]["TargetGroups"] if r.get("Weight", 1) > 0]
        demand(len(groups) == 1, "Listener does not exclusively route to one target group")
        return groups[0]
    group = action.get("TargetGroupArn")
    demand(group, "Missing ALB forward target group")
    return group


def targets(alb, group, port):
    rows = alb.describe_target_health(TargetGroupArn=group)["TargetHealthDescriptions"]
    demand(len(rows) == 2 and all(r["TargetHealth"]["State"] == "healthy" and r["Target"]["Port"] == port
                                  for r in rows), "Expected exactly two healthy ALB targets")
    return {r["Target"]["Id"] for r in rows}


def routing(alb, public_rule, test_rule, old_group, green_group, port, ips):
    demand(public_rule != test_rule and old_group != green_group, "Public and private ALB routing are not distinct")
    demand(rule_group(alb, public_rule) == old_group and rule_group(alb, test_rule) == green_group,
           "ALB rules do not pin public blue and private green")
    blue = targets(alb, old_group, port)
    demand(len(blue) == 2 and not (blue & ips) and targets(alb, green_group, port) == ips,
           "Private test rule targets are not exactly the healthy approved candidate IPs")


def remaining(hook, now):
    deadline = hook.get("expiresAt")
    demand(isinstance(deadline, datetime) and deadline.tzinfo is not None
           and hook.get("timeoutAction") == "ROLLBACK", "Hook lacks an AWS deadline or rollback default")
    seconds = (deadline - now()).total_seconds()
    demand(seconds >= 12, "Insufficient hook time; default remains rollback")
    return seconds


def decide(ecs, alb, *, arn, service_arn, cluster_arn, task_definition, image, digest,
           read_tasks, original_hosts, public_rule, test_rule, old_group, green_group, port, smoke,
           now=lambda: datetime.now(timezone.utc)):
    state = deployment(ecs, arn)
    if state.get("status") in TERMINAL:
        raise RuntimeError("Candidate ECS deployment ended without success")
    if state.get("status") == "SUCCESSFUL":
        raise RuntimeError("Deployment finished without this approved gate proving its candidate")
    hooks = hooks_at_pause(state)
    demand(len(hooks) <= 1, "Unexpected number of awaiting PAUSE hooks")
    if not hooks:
        return False
    hook = hooks[0]
    hook_id = hook.get("hookId")
    demand(isinstance(hook_id, str) and hook_id, "Native PAUSE hook ID unavailable")
    ref = owned_revision(ecs, state, service_arn, cluster_arn, task_definition)
    try:
        remaining(hook, now)
        ready_revision(state)
        owned_task(ecs, task_definition, image)
        rows, ips = candidate_tasks(read_tasks(), original_hosts, task_definition, digest)
        routing(alb, public_rule, test_rule, old_group, green_group, port, ips)
        smoke(rows, max(1, min(105, int(remaining(hook, now) - 10))))
        fresh = deployment(ecs, arn)
        fresh_hooks = hooks_at_pause(fresh)
        demand(len(fresh_hooks) == 1 and fresh_hooks[0].get("hookId") == hook_id,
               "The approved PAUSE hook moved while smoke was running")
        demand(owned_revision(ecs, fresh, service_arn, cluster_arn, task_definition) == ref,
               "Candidate native service revision changed during smoke")
        ready_revision(fresh)
        current, current_ips = candidate_tasks(read_tasks(), original_hosts, task_definition, digest)
        demand({x["taskArn"] for x in current} == {x["taskArn"] for x in rows} and current_ips == ips,
               "The smoked candidate tasks changed before continue")
        routing(alb, public_rule, test_rule, old_group, green_group, port, ips)
        remaining(fresh_hooks[0], now)
    except Exception:
        # Roll back only an awaiting hook whose identity we still own; otherwise let
        # the unchanged AWS timeout/rollback policy handle it. Never retry CONTINUE.
        try:
            fresh = deployment(ecs, arn)
            fresh_hooks = hooks_at_pause(fresh)
            if (len(fresh_hooks) == 1 and fresh_hooks[0].get("hookId") == hook_id
                    and owned_revision(ecs, fresh, service_arn, cluster_arn, task_definition) == ref):
                ecs.continue_service_deployment(serviceDeploymentArn=arn, hookId=hook_id, action="ROLLBACK")
        except Exception:
            pass
        raise
    result = ecs.continue_service_deployment(serviceDeploymentArn=arn, hookId=hook_id, action="CONTINUE")
    demand(result.get("serviceDeploymentArn") == arn, "ECS did not confirm the exact gate ARN")
    return True
