"""Read-only: is the staging address reserved, and which website address do services use? Prints no secrets."""
import boto3

IP = "16.171.164.5"
ec2, ecs = boto3.client("ec2"), boto3.client("ecs")
found = ec2.describe_addresses(Filters=[{"Name": "public-ip", "Values": [IP]}])["Addresses"]
print("reserved (Elastic IP):", bool(found))
for a in found:
    print(" attached:", bool(a.get("AssociationId")), "to instance:", bool(a.get("InstanceId")),
          "name:", [t["Value"] for t in a.get("Tags", []) if t["Key"] == "Name"])
arns = [a for p in ecs.get_paginator("list_services").paginate(cluster="amaris-ecs-staging") for a in p["serviceArns"]]
for n in range(0, len(arns), 10):
    for s in ecs.describe_services(cluster="amaris-ecs-staging", services=arns[n:n + 10])["services"]:
        td = ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
        print("service", s["serviceName"], "v", td["revision"], "running", s["runningCount"])
        for c in td["containerDefinitions"]:
            env = {e["name"]: e["value"] for e in c.get("environment", [])}
            secret = "PUBLIC_SITE_URL" in {e["name"] for e in c.get("secrets", [])}
            v = env.get("PUBLIC_SITE_URL")
            print("  ", c["name"], "| site URL is staging address:", (v.rstrip("/") == f"https://{IP}") if v else "unset",
                  "| from secret:", secret,
                  "| cert tool:", any(w in (c["name"] + c["image"]).lower() for w in ("cert", "acme", "lego", "caddy", "traefik")))
