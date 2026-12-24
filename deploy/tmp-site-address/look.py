"""Read-only: how the website containers get settings, and what serves the public address. Prints names, not values."""
import json, urllib.request
import boto3

IP = "16.171.164.5"
ec2, ecs = boto3.client("ec2"), boto3.client("ecs")
svc = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"][0]
td = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
for c in td["containerDefinitions"]:
    env = {e["name"]: e["value"] for e in c.get("environment", [])}
    print("VARS", c["name"], "| envfiles", len(c.get("environmentFiles", [])), "| custom command", bool(c.get("command")),
          "| names", sorted(env), "| secret names", sorted(e["name"] for e in c.get("secrets", [])))
    print("VARS   holding the staging address:", sorted(k for k, v in env.items() if IP in v),
          "| holding chatgpt.site:", sorted(k for k, v in env.items() if "chatgpt.site" in v),
          "| command mentions PUBLIC_SITE_URL:", "PUBLIC_SITE_URL" in " ".join(c.get("command") or []))
for r in ec2.describe_instances(Filters=[{"Name": "ip-address", "Values": [IP]}])["Reservations"]:
    for i in r["Instances"]:
        print("HOST", [t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"], i["InstanceType"], "started", i["LaunchTime"])
ssm = boto3.client("ssm")
try:
    for a in ssm.list_associations()["Associations"]:
        print("SSM-ASSOC", a.get("AssociationName") or a["Name"], a.get("ScheduleExpression"))
except Exception as e:
    print("SSM-ASSOC error", type(e).__name__)
for region_sched in ("scheduler",):
    try:
        for s in boto3.client(region_sched).list_schedules()["Schedules"]:
            print("SCHEDULE", s["Name"], s["State"])
    except Exception as e:
        print("SCHEDULE error", type(e).__name__)
try:
    rows = json.load(urllib.request.urlopen(f"https://crt.sh/?q={IP}&output=json", timeout=45))
    print("CERTS", len(rows))
    for d in sorted({(x["not_before"], x["not_after"]) for x in rows})[-15:]:
        print("CERT", *d)
except Exception as e:
    print("CERTS error", type(e).__name__, e)
