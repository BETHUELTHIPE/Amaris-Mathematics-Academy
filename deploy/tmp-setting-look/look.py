"""TEMPORARY, look only: is one setting present on the staging website? Prints yes/no answers, never values."""
import boto3
NAME = "PASSWORD_RECOVERY_SIGNING_SECRET"
aws = lambda n: boto3.client(n, region_name="eu-north-1")
ecs, ssm, sm = aws("ecs"), aws("ssm"), aws("secretsmanager")
svc, = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"]
task = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
print("LOOK task version", task["revision"])


def fetch(ref):
    if ":secretsmanager:" in ref:
        return sm.get_secret_value(SecretId=":".join(ref.split(":")[:7]))["SecretString"]
    return ssm.get_parameter(Name=ref.split(":parameter")[-1], WithDecryption=True)["Parameter"]["Value"]


def long_enough(value):
    return "at least 43 characters: " + str(len(value.strip().strip("'\"")) >= 43)


for box in task["containerDefinitions"]:
    plain = {e["name"]: e["value"] for e in box.get("environment", [])}
    refs = {e["name"]: e["valueFrom"] for e in box.get("secrets", [])}
    print("LOOK", box["name"], "names it directly:", NAME in plain or NAME in refs,
          "| start script names it:", NAME in " ".join(box.get("entryPoint", []) + box.get("command", [])))
    if NAME in plain:
        print("LOOK", box["name"], long_enough(plain[NAME]))
    if NAME in refs:
        print("LOOK", box["name"], long_enough(fetch(refs[NAME])))
    if "AMARIS_RUNTIME_ENV" in refs:
        lines = [x.strip().removeprefix("export ") for x in fetch(refs["AMARIS_RUNTIME_ENV"]).splitlines()]
        found = [x.split("=", 1)[1] for x in lines if x.startswith(NAME + "=")]
        print("LOOK", box["name"], "settings file has it:", bool(found), *(long_enough(v) for v in found))
