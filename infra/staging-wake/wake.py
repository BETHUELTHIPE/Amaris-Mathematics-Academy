"""Wake only the opted-in Amaris Stockholm staging web tier."""
from datetime import datetime, time
import json
import os
import re
import ssl
import subprocess
from zoneinfo import ZoneInfo

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
EXPECTED_COUNT = 2
TIMEZONE = ZoneInfo("Africa/Johannesburg")
APPROVED_ORIGINS = {"https://51.20.206.175", "https://16.171.164.5"}


def aws(*args, parse=True):
    value = subprocess.check_output(
        ["aws", *args, "--region", REGION, "--output", "json", "--no-cli-pager"],
        text=True,
    )
    return json.loads(value) if parse else value


def tags(row):
    return {tag["Key"]: tag["Value"] for tag in row.get("Tags", [])}


def verify_topology(call, host_ids):
    if call("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise ValueError("Unexpected AWS account")
    if len(set(host_ids)) != EXPECTED_COUNT or len(host_ids) != EXPECTED_COUNT or not all(
        re.fullmatch("i-[0-9a-f]{17}", item) for item in host_ids
    ):
        raise ValueError("Exactly two approved instance IDs are required")
    selected = [row for group in call("ec2", "describe-instances", "--instance-ids", *host_ids)["Reservations"]
                for row in group["Instances"]]
    if {i["InstanceId"] for i in selected} != set(host_ids) or len(selected) != EXPECTED_COUNT:
        raise ValueError("Host inventory is incomplete")
    if len({i["VpcId"] for i in selected}) != 1:
        raise ValueError("Hosts are not in the same staging VPC")
    if call("autoscaling", "describe-auto-scaling-instances", "--instance-ids", *host_ids)["AutoScalingInstances"]:
        raise ValueError("Auto Scaling hosts must not be started by this control")
    if call("ec2", "describe-addresses", "--filters", "Name=instance-id,Values=" + ",".join(host_ids))["Addresses"]:
        raise ValueError("Public gateway hosts are excluded")
    routes = [r for table in call("ec2", "describe-route-tables", "--filters",
                                 "Name=vpc-id,Values=" + selected[0]["VpcId"])["RouteTables"]
              for r in table["Routes"]]
    nic_ids = {n["NetworkInterfaceId"] for i in selected for n in i["NetworkInterfaces"]}
    if any(r.get("InstanceId") in host_ids or r.get("NetworkInterfaceId") in nic_ids for r in routes):
        raise ValueError("VPC route targets are excluded")
    for row in selected:
        marked = tags(row)
        if (marked.get("AmarisStagingPowerRole") != "web"
                or row.get("RootDeviceType") != "ebs"
                or row.get("SourceDestCheck") is not True
                or row.get("InstanceLifecycle")
                or row["State"]["Name"] not in {"running", "stopped", "pending"}):
            raise ValueError("A host is not an eligible staging web host")
    status = call("ecs", "describe-services", "--cluster", CLUSTER, "--services", SERVICE)
    if status["failures"] or len(status["services"]) != 1:
        raise ValueError("The staging web service could not be verified")
    service = status["services"][0]
    prefix = f"arn:aws:ecs:{REGION}:{ACCOUNT}:service/{CLUSTER}/{SERVICE}"
    if (service["serviceArn"] != prefix or service["status"] != "ACTIVE"
            or service.get("launchType") != "EC2" or service["desiredCount"] not in {0, EXPECTED_COUNT}
            or service["pendingCount"] or len(service["deployments"]) != 1
            or service["deployments"][0].get("rolloutState") != "COMPLETED"):
        raise ValueError("Service not in the expected, stable staging state")
    return selected, service


def check_login(origin):
    if origin not in APPROVED_ORIGINS:
        raise ValueError("Unapproved staging HTTPS origin")
    # Reject redirects: readiness must come from the known staging origin.
    from urllib.request import HTTPRedirectHandler, HTTPSHandler, build_opener

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    ctx = ssl.create_default_context()
    with build_opener(NoRedirect(), HTTPSHandler(context=ctx)).open(origin + "/login", timeout=12) as reply:
        if reply.status != 200:
            raise ValueError("Staging login is not ready")


def wake(call, host_ids, origin, now, apply, check=check_login):
    if origin not in APPROVED_ORIGINS:
        raise ValueError("Unapproved staging HTTPS origin")
    if now.tzinfo is None:
        raise ValueError("A timezone-aware clock is required")
    if apply and not time(10) <= now.astimezone(TIMEZONE).time() < time(21):
        raise ValueError("Manual wake is restricted to 10:00–21:00 SAST")
    hosts, service = verify_topology(call, host_ids)
    stopped = [row["InstanceId"] for row in hosts if row["State"]["Name"] == "stopped"]
    desired = service["desiredCount"]
    if not apply:
        return {"mode": "observe", "hosts_to_start": len(stopped), "web_replicas": desired}

    if stopped:
        call("ec2", "start-instances", "--instance-ids", *stopped)
    call("ec2", "wait", "instance-status-ok", "--instance-ids", *host_ids, parse=False)
    if desired == 0:
        call("ecs", "update-service", "--cluster", CLUSTER, "--service", SERVICE,
             "--desired-count", str(EXPECTED_COUNT))
    call("ecs", "wait", "services-stable", "--cluster", CLUSTER, "--services", SERVICE, parse=False)
    _, active = verify_topology(call, host_ids)
    if active["desiredCount"] != EXPECTED_COUNT or active["runningCount"] != EXPECTED_COUNT:
        raise ValueError("The two staging web replicas are not running")
    check(origin)
    return {"mode": "wake", "hosts_started": len(stopped),
            "web_replicas": active["runningCount"], "https_login": 200}


if __name__ == "__main__":
    result = wake(aws, os.environ["STAGING_WEB_HOSTS"].split(","),
                  os.environ["STAGING_ORIGIN"], datetime.now(TIMEZONE),
                  os.environ["WAKE_MODE"] == "wake")
    print(json.dumps(result))
