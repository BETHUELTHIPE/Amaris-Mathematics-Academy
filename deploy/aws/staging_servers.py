"""Show, stop and start the AWS staging servers without paying for ones nothing uses.

python deploy/aws/staging_servers.py report|stop-idle|stop-all|start
"""

import argparse
import sys

REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"

# Servers staging needs. A server can look empty in ECS and still matter: the second host was
# set up with an older Valkey as a plain container that ECS does not know about.
NEEDED = {
    "amaris-aws-staging": "website address and background jobs",
    "amaris-ecs-staging-second-host": "older Valkey, outside ECS; check it is unused before removing",
    "amaris-ecs-staging-public-16gib": "website, Airflow relay and monitoring",
    "amaris-ecs-staging-private-16gib": "website, live job queue, Airflow and upload worker",
}
# Replaced servers that may be stopped. Anything not listed in either group is left alone.
REPLACED = {
    "amaris-ecs-staging-public-8gib",
    "amaris-ecs-staging-private-8gib",
    "amaris-ecs-staging-my-library-temporary-a",
    "amaris-ecs-staging-my-library-temporary-c",
}
# Linux on-demand prices in Stockholm, USD per hour, December 2026.
HOURLY = {"t4g.small": 0.0172, "t4g.medium": 0.0344, "t4g.large": 0.0688, "t4g.xlarge": 0.1376, "r7g.large": 0.1139}
HOURS_PER_MONTH = 730


class Refused(Exception):
    """A safety check failed, so nothing was changed."""


def monthly(kind):
    return HOURLY.get(kind, 0) * HOURS_PER_MONTH


def load(ec2, ecs):
    """Return the known staging servers by name, with the ECS task count of each."""
    arns = [
        arn
        for status in ("ACTIVE", "DRAINING")
        for page in ecs.get_paginator("list_container_instances").paginate(cluster=CLUSTER, status=status)
        for arn in page["containerInstanceArns"]
    ]
    tasks = {}
    if arns:
        reply = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=arns)
        if reply.get("failures"):
            raise Refused("ECS did not describe every server")
        for host in reply["containerInstances"]:
            tasks[host["ec2InstanceId"]] = host["runningTasksCount"] + host["pendingTasksCount"]
    servers = {}
    filters = [{"Name": "tag:Name", "Values": sorted(set(NEEDED) | REPLACED)}]
    for page in ec2.get_paginator("describe_instances").paginate(Filters=filters):
        for instance in (i for r in page["Reservations"] for i in r["Instances"]):
            if instance["State"]["Name"] in ("terminated", "shutting-down"):
                continue
            name = next(t["Value"] for t in instance["Tags"] if t["Key"] == "Name")
            if name in servers:
                raise Refused(f"Two servers are named {name}")
            servers[name] = {
                "id": instance["InstanceId"],
                "type": instance["InstanceType"],
                "state": instance["State"]["Name"],
                "public": bool(instance.get("PublicIpAddress")),
                "tasks": tasks.get(instance["InstanceId"], 0),
            }
    return servers


def idle(servers):
    """Return the replaced servers that are running, refusing if any of them is in use."""
    chosen = {n: s for n, s in servers.items() if n in REPLACED and s["state"] == "running"}
    for name, server in chosen.items():
        if server["tasks"]:
            raise Refused(f"{name} is running {server['tasks']} ECS task(s)")
        if server["public"]:
            raise Refused(f"{name} has a public address")
    return chosen


def report(servers):
    for name, server in sorted(servers.items()):
        role = NEEDED.get(name, "replaced, not needed")
        price = f"${monthly(server['type']):.0f}/month if left on"
        print(f"{name}: {server['type']}, {server['state']}, {server['tasks']} ECS task(s), {price} ({role})")
    running = sum(monthly(s["type"]) for s in servers.values() if s["state"] == "running")
    print(f"Servers running now cost about ${running:.0f} a month before tax.")


def change(ec2, action, chosen):
    if not chosen:
        print("Nothing to change.")
        return
    ids = [server["id"] for server in chosen.values()]
    if action == "start":
        ec2.start_instances(InstanceIds=ids)
        waiter = "instance_running"
    else:
        ec2.stop_instances(InstanceIds=ids)
        waiter = "instance_stopped"
    ec2.get_waiter(waiter).wait(InstanceIds=ids, WaiterConfig={"Delay": 5, "MaxAttempts": 60})
    saved = sum(monthly(server["type"]) for server in chosen.values())
    print(f"{'Started' if action == 'start' else 'Stopped'}: {', '.join(sorted(chosen))} (about ${saved:.0f} a month)")


def main(argv, ec2, ecs):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("report", "stop-idle", "stop-all", "start"))
    action = parser.parse_args(argv).action
    servers = load(ec2, ecs)
    if action == "stop-idle":
        change(ec2, action, idle(servers))
    elif action == "stop-all":
        change(ec2, action, {n: s for n, s in servers.items() if s["state"] == "running"})
    elif action == "start":
        missing = sorted(set(NEEDED) - set(servers))
        if missing:
            raise Refused(f"Not found: {', '.join(missing)}")
        change(ec2, action, {n: s for n, s in servers.items() if n in NEEDED and s["state"] == "stopped"})
    report(load(ec2, ecs))


if __name__ == "__main__":
    import boto3

    try:
        main(sys.argv[1:], boto3.client("ec2", region_name=REGION), boto3.client("ecs", region_name=REGION))
    except Refused as error:
        sys.exit(f"Stopped without changes: {error}")
