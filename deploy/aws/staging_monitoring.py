"""Keep staging's monitoring as this repository describes it.

python deploy/aws/staging_monitoring.py check   show what differs; changes nothing
python deploy/aws/staging_monitoring.py apply   update the alarms, then Prometheus, Grafana and Flower

The website is not touched. If the updated tools do not measure every website copy and the job
worker within a few minutes, the previous version is put back.
"""

import argparse
import base64
import hashlib
import io
import json
import sys
import tarfile
import time
from pathlib import Path

REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-staging-private-native-monitors-v1"
HOST_NAME = "amaris-ecs-staging-public-16gib"
CONFIG = Path(__file__).resolve().parents[2] / "monitoring/staging/config"
CONFIG_ROOT = "/opt/amaris-staging/native-monitors-config"
TARGET_GROUPS = ("amaris-staging-stateless", "amaris-staging-web-green")
WEBSITE_LOGS = "/ecs/amaris-staging/monitored-apps-v1"
# Gunicorn logs this at ERROR level on every normal release.
NORMAL = "[2026-12-23 10:52:17 +0000] [1] [ERROR] Worker (pid:16) was sent SIGTERM!"
CRASHES = (
    '{"level": "ERROR", "event": "page_crashed", "route": "x"}',
    "[2026-12-23 10:52:17 +0000] [1] [ERROR] Worker (pid:16) was sent SIGKILL! Perhaps out of memory?",
    "Traceback (most recent call last):",
    "TypeError: x is not a function",
)
# A regular expression cannot be combined with an exclusion. So this looks for the website's own "ERROR" with its
# quotes, which Gunicorn's normal line lacks, and spells out the characters AWS may read as syntax.
PATTERN = (
    r"%\x22ERROR\x22|SIGKILL|CRITICAL|FATAL|Traceback|Exception\x3a|Error\x3a|\x5bcrit\x5d|\x5bemerg\x5d|panic\x3a%"
)


class Refused(Exception):
    """Something was not as expected, so nothing more was changed."""


def check(ok, message):
    if not ok:
        raise Refused(message)


def alarm_changes(groups, balancer):
    """The alarms that missed an outage or never went quiet, by name."""

    def hosts(metric, statistic, fallback):
        queries = [
            {
                "Id": f"g{n}",
                "ReturnData": False,
                "MetricStat": {
                    "Period": 60,
                    "Stat": statistic,
                    "Metric": {
                        "Namespace": "AWS/ApplicationELB",
                        "MetricName": metric,
                        "Dimensions": [
                            {"Name": "LoadBalancer", "Value": balancer},
                            {"Name": "TargetGroup", "Value": groups[name]},
                        ],
                    },
                },
            }
            for n, name in enumerate(TARGET_GROUPS)
        ]
        total = " + ".join(f"FILL({q['Id']}, {fallback})" for q in queries)
        return [*queries, {"Id": "total", "Expression": total, "Label": metric, "ReturnData": True}]

    return {
        # Each release moves visitors to the other group, so one group alone is empty half the time.
        "amaris-staging-no-healthy-targets": {
            "AlarmDescription": "No website copy is answering, in either release group.",
            "Metrics": hosts("HealthyHostCount", "Maximum", 0),
            "EvaluationPeriods": 3,
            "DatapointsToAlarm": 3,
            "Threshold": 1.0,
            "ComparisonOperator": "LessThanThreshold",
            "TreatMissingData": "breaching",
        },
        "amaris-staging-unhealthy-targets": {
            "AlarmDescription": "A website copy is failing its health check, in either release group.",
            "Metrics": hosts("UnHealthyHostCount", "Maximum", 0),
            "EvaluationPeriods": 3,
            "DatapointsToAlarm": 2,
            "Threshold": 1.0,
            "ComparisonOperator": "GreaterThanOrEqualToThreshold",
            "TreatMissingData": "notBreaching",
        },
        # The percentage is of the 288 MB reserved, not of the 636 MB limit: 190% is 547 MB. Normal use is
        # about 155%, so the old 150% stayed on and could not e-mail again. No data means no worker.
        "amaris-staging-ecs-singleton-jobs-memory-high": {
            "AlarmDescription": "The background jobs have stopped, or use nearly all their memory.",
            "Namespace": "AWS/ECS",
            "MetricName": "MemoryUtilization",
            "Dimensions": [
                {"Name": "ClusterName", "Value": CLUSTER},
                {"Name": "ServiceName", "Value": "amaris-staging-singleton-jobs"},
            ],
            "Statistic": "Average",
            "Period": 60,
            "EvaluationPeriods": 10,
            "DatapointsToAlarm": 8,
            "Threshold": 190.0,
            "ComparisonOperator": "GreaterThanOrEqualToThreshold",
            "TreatMissingData": "breaching",
        },
    }


def differs(current, wanted):
    """Compare only what this file sets. AWS returns metric queries in its own order."""

    def tidy(value):
        if isinstance(value, dict):
            return {k: tidy(v) for k, v in value.items()}
        if isinstance(value, list):
            return sorted((tidy(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
        return value

    return sorted(k for k, v in wanted.items() if tidy(current.get(k)) != tidy(v))


def alarms(aws, apply):
    cloudwatch, logs, elb = (aws(name) for name in ("cloudwatch", "logs", "elbv2"))
    rows = elb.describe_target_groups(Names=list(TARGET_GROUPS))["TargetGroups"]
    groups = {row["TargetGroupName"]: row["TargetGroupArn"].split(":")[-1] for row in rows}
    (balancer,) = {arn.split(":loadbalancer/")[-1] for row in rows for arn in row["LoadBalancerArns"]}
    wanted = alarm_changes(groups, balancer)
    found = {a["AlarmName"]: a for a in cloudwatch.describe_alarms(AlarmNames=list(wanted))["MetricAlarms"]}
    check(set(found) == set(wanted), "An expected alarm does not exist")
    for name, spec in wanted.items():
        changed = differs(found[name], spec)
        print("ALARM", name, "differs in " + ", ".join(changed) if changed else "is up to date", flush=True)
        if changed and apply:
            check(found[name]["AlarmActions"], "The alarm e-mails nobody: " + name)
            keep = {k: found[name][k] for k in ("ActionsEnabled", "AlarmActions", "OKActions")}
            cloudwatch.put_metric_alarm(AlarmName=name, **keep, **spec)

    # Website errors had no alarm. Adding to the metric that an alarm already watches costs nothing extra.
    sample = [NORMAL, *CRASHES]
    caught = {
        m["eventMessage"] for m in logs.test_metric_filter(filterPattern=PATTERN, logEventMessages=sample)["matches"]
    }
    check(caught == set(CRASHES), "The website error pattern does not match what it should")
    source = "/amaris/mathematics-academy/staging"
    (watched,) = [
        f["metricTransformations"][0]
        for f in logs.describe_metric_filters(logGroupName=source)["metricFilters"]
        if f["filterName"] == "amaris-staging-bug-errors-v1"
    ]
    names = [f["filterName"] for f in logs.describe_metric_filters(logGroupName=WEBSITE_LOGS)["metricFilters"]]
    print(
        "WEBSITE ERRORS", "are watched" if "amaris-staging-website-errors" in names else "are not watched", flush=True
    )
    if apply:
        logs.put_metric_filter(
            logGroupName=WEBSITE_LOGS,
            filterName="amaris-staging-website-errors",
            filterPattern=PATTERN,
            metricTransformations=[watched],
        )


def pack(folder=CONFIG):
    """The same files always give the same name, so an unchanged folder is not sent twice."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        for path in sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
            info = tarfile.TarInfo(str(path.relative_to(folder)))
            info.size, info.mode = path.stat().st_size, 0o644
            tar.addfile(info, io.BytesIO(path.read_bytes()))
    return hashlib.sha256(data.getvalue()).hexdigest()[:12], data.getvalue()


def new_definition(spec, folder, fields):
    """The running definition with this repository's settings. Images, limits and data folders stay."""
    new = json.loads(json.dumps({k: v for k, v in spec.items() if k in fields}))
    boxes = {box["name"]: box for box in new["containerDefinitions"]}
    check(set(boxes) == {"grafana", "prometheus", "discovery", "flower"}, "Unexpected monitoring containers")
    (config,) = [v for v in new["volumes"] if v["name"] == "config"]
    config["host"]["sourcePath"] = folder

    def setting(box, name, value):
        box["environment"] = [e for e in box.get("environment", []) if e["name"] != name] + [
            {"name": name, "value": value}
        ]

    home = "/amaris-monitor/config/dashboards/website-and-jobs.json"
    setting(boxes["grafana"], "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH", home)
    # The admin's read-only link carries no live connection, so do not let Grafana keep trying one.
    setting(boxes["grafana"], "GF_LIVE_MAX_CONNECTIONS", "0")
    (bind,) = [e["value"] for e in boxes["flower"]["environment"] if e["name"] == "AMARIS_FLOWER_BIND"]
    (login,) = [s for s in boxes["flower"]["secrets"] if s["name"] == "FLOWER_BASIC_AUTH"]
    setting(boxes["discovery"], "AMARIS_FLOWER_BIND", bind)
    others = [s for s in boxes["discovery"].get("secrets", []) if s["name"] != "FLOWER_BASIC_AUTH"]
    boxes["discovery"]["secrets"] = [*others, login]
    return new


def shell(ssm, host, command, limit=60):
    sent = ssm.send_command(
        InstanceIds=[host],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": [command], "executionTimeout": [str(limit)]},
        Comment="Staging monitoring settings",
    )["Command"]["CommandId"]
    end = time.monotonic() + limit + 30
    while time.monotonic() < end:
        time.sleep(2)
        try:
            reply = ssm.get_command_invocation(CommandId=sent, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if reply["Status"] not in ("Pending", "InProgress", "Delayed"):
            return reply["Status"] == "Success", reply["StandardOutputContent"]
    return False, ""


def measured(output):
    """Is every website copy measured, the job worker too, and can Grafana read the results?"""
    try:
        targets, health = output.strip().splitlines()[-2:]
        rows = json.loads(targets)["data"]["activeTargets"]
        good = json.loads(health)["status"] == "OK"
    except (ValueError, KeyError, TypeError):
        return False
    up = [row["labels"]["job"] for row in rows if row["health"] == "up"]
    return good and len(up) == len(rows) and up.count("amaris-staging-django") >= 2 and "amaris-staging-jobs" in up


def tools(aws, apply):
    ecs, ec2, ssm = (aws(name) for name in ("ecs", "ec2", "ssm"))
    service = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"][0]
    old = service["taskDefinition"]
    spec = ecs.describe_task_definition(taskDefinition=old)["taskDefinition"]
    version, archive = pack()
    folder = f"{CONFIG_ROOT}/{version}"
    fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    new = new_definition(spec, folder, fields)
    current = {k: v for k, v in spec.items() if k in fields}
    if not differs(current, new):
        print("TOOLS are up to date", flush=True)
        return
    print("TOOLS differ from this repository", flush=True)
    if not apply:
        return
    check(service["runningCount"] == 1 and len(service["deployments"]) == 1, "The monitoring tools are not settled")
    filters = [{"Name": "tag:Name", "Values": [HOST_NAME]}, {"Name": "instance-state-name", "Values": ["running"]}]
    (host,) = [i["InstanceId"] for r in ec2.describe_instances(Filters=filters)["Reservations"] for i in r["Instances"]]
    (runtime,) = [v["host"]["sourcePath"] for v in new["volumes"] if v["name"] == "runtime"]
    (image,) = [box["image"] for box in new["containerDefinitions"] if box["name"] == "prometheus"]
    data = base64.b64encode(archive).decode()
    ok, output = shell(
        ssm,
        host,
        f"set -eu; mkdir -p {folder}; echo {data} | base64 -d | tar -x -C {folder}; chmod -R a+rX {CONFIG_ROOT}; "
        f"docker run --rm --pull never --network none --entrypoint /bin/promtool -v {folder}:/amaris-monitor/config:ro "
        f"-v {runtime}:/amaris-monitor/runtime:ro {image} check config /amaris-monitor/config/prometheus.yml",
    )
    check(ok and "6 rules found" in output, "The server did not accept the new settings")
    candidate = ecs.register_task_definition(**new)["taskDefinition"]["taskDefinitionArn"]
    (bind,) = [
        e["value"]
        for box in new["containerDefinitions"]
        for e in box.get("environment", [])
        if e["name"] == "GF_SERVER_HTTP_ADDR"
    ]
    look = (
        f"curl -s -m 5 'http://{bind}:9090/admin/monitoring/prometheus/api/v1/targets?state=active'; echo; "
        f"curl -s -m 5 http://{bind}:3000/admin/monitoring/grafana/api/datasources/uid/amaris-prometheus/health; echo"
    )

    def settled(definition):
        row = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"][0]
        return row["taskDefinition"] == definition and row["runningCount"] == 1 and len(row["deployments"]) == 1

    def wait(condition, limit):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if condition():
                return True
            time.sleep(5)
        return False

    try:
        ecs.update_service(cluster=CLUSTER, service=SERVICE, taskDefinition=candidate)
        check(wait(lambda: settled(candidate), 300), "The updated tools did not start")
        check(wait(lambda: measured(shell(ssm, host, look, 20)[1]), 240), "The updated tools do not measure staging")
    except BaseException:
        ecs.update_service(cluster=CLUSTER, service=SERVICE, taskDefinition=old)
        print("PUT BACK", old.rsplit("/", 1)[-1], wait(lambda: settled(old), 300), flush=True)
        raise
    print("TOOLS updated", old.rsplit("/", 1)[-1], "to", candidate.rsplit("/", 1)[-1], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("check", "apply"))
    apply = parser.parse_args().action == "apply"

    import boto3

    def aws(name):
        return boto3.client(name, region_name=REGION)

    try:
        alarms(aws, apply)
        tools(aws, apply)
    except Refused as error:
        print("STOPPED:", error, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
