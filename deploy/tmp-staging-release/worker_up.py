"""TEMPORARY: switch the job worker back on (the queue was empty), confirm the queue stays up, and list the registry clean-up rules."""
import json, time
exec(open("deploy/tmp-staging-release/look.py").read().split("\nWEB = ")[0])
W, Q = "amaris-staging-singleton-jobs", "amaris-staging-valkey-recovery"
def state(): return {s["serviceName"]: (s["desiredCount"], s["runningCount"]) for s in ecs.describe_services(cluster=C, services=[W, Q])["services"]}
say("BEFORE", state())
assert state()[Q] == (1, 1), "the queue is not up"
ecs.update_service(cluster=C, service=W, desiredCount=1)
for _ in range(36):
    if state()[W] == (1, 1): break
    time.sleep(5)
time.sleep(15)
say("AFTER", state())
assert state() == {W: (1, 1), Q: (1, 1)}
ecr = boto3.client("ecr", region_name=R)
for repo in ("amaris-staging-frontend", "amaris-staging-backend"):
    try: rules = json.loads(ecr.get_lifecycle_policy(repositoryName=repo)["lifecyclePolicyText"])["rules"]
    except ecr.exceptions.ClientError as e: say("RULES", repo, e.response["Error"]["Code"]); continue
    for r in rules: say("RULE", repo, r["rulePriority"], json.dumps(r["selection"]))
