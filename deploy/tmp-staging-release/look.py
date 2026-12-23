"""TEMPORARY, look-only: how staging's job worker starts. Prints names only, never values."""
import json, re, boto3
C = "amaris-ecs-staging"; ecs = boto3.client("ecs", region_name="eu-north-1")
clean = lambda s: re.sub(r"\w+://\S+", "URL", re.sub(r"[\w.-]+\.(?:amazonaws|supabase)\.com?", "NAME", re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", str(s)))))
for s in ("amaris-staging-singleton-jobs", "amaris-web-staging-stateless"):
    v = ecs.describe_services(cluster=C, services=[s])["services"][0]; d = v["deploymentConfiguration"]
    print("SERVICE", s, v["taskDefinition"].split("/")[-1], v["desiredCount"], v["runningCount"], d.get("minimumHealthyPercent"), d.get("maximumPercent"), flush=True)
    for c in ecs.describe_task_definition(taskDefinition=v["taskDefinition"])["taskDefinition"]["containerDefinitions"]:
        print(" BOX", c["name"], c["image"].split("/")[-1], c.get("memory"), c.get("memoryReservation"), "health", clean(c.get("healthCheck", {}).get("command")))
        if c["name"] != "frontend":
            print("  ENTRY", clean(c.get("entryPoint"))[:1500]); print("  COMMAND", clean(c.get("command"))[:1500])
            print("  ENV", sorted(x["name"] for x in c.get("environment", []))); print("  FLAGS", [(x["name"], x["value"]) for x in c.get("environment", []) if x["value"].lower() in ("true", "false", "1", "0")]); print("  SECRETS", sorted(x["name"] for x in c.get("secrets", [])))
