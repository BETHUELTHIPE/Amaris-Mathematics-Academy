"""TEMPORARY, read-only: how the website's start-up script loads its settings. Hosts, numbers and long values are hidden."""
import boto3, re
ecs = boto3.client("ecs", region_name="eu-north-1")
for service, name in (("amaris-web-staging-stateless", "backend"), ("amaris-staging-singleton-jobs", "celery-worker")):
    s, = ecs.describe_services(cluster="amaris-ecs-staging", services=[service])["services"]
    c, = [c for c in ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]["containerDefinitions"] if c["name"] == name]
    print("SETTINGS", name, "secrets:", sorted(e["name"] for e in c.get("secrets", [])))
    text = "\n".join(c.get("entryPoint", []) + ["--command--"] + c.get("command", []))
    text = re.sub(r"[\w.+-]+@[\w.-]+|[\w-]+(\.[\w-]+){2,}|arn:\S+|\d{6,}|[A-Za-z0-9+/_=-]{45,}", "HIDDEN", text)
    for line in text.split("\n"):
        print("SCRIPT", name, line[:700])
