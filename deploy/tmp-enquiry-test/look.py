"""TEMPORARY, read-only: where the enquiry reply switch is set on staging."""
import boto3, re
ecs = boto3.client("ecs", region_name="eu-north-1")
for service, box in (("amaris-web-staging-stateless", "backend"), ("amaris-staging-singleton-jobs", None)):
    s, = ecs.describe_services(cluster="amaris-ecs-staging", services=[service])["services"]
    td = ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
    print(service, td["revision"])
    for c in td["containerDefinitions"]:
        text = "\n".join(c.get("entryPoint", []) + c.get("command", []))
        print(c["name"], "in env:", [e["value"] for e in c.get("environment", []) if e["name"] == "AI_ENQUIRY_AUTOREPLY_ENABLED"],
              "as secret:", any(e["name"] == "AI_ENQUIRY_AUTOREPLY_ENABLED" for e in c.get("secrets", [])), "website API address:", [e["value"] for e in c.get("environment", []) if e["name"] in ("CMS_API_URL", "DJANGO_ADMIN_URL")], "env files:", len(c.get("environmentFiles", [])), "in start-up script:", re.findall(r"AI_ENQUIRY_AUTOREPLY_ENABLED\W{0,6}\w*", text))
