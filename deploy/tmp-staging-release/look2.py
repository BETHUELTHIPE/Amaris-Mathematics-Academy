"""TEMPORARY, look-only: why the queue task does not start."""
exec(open("deploy/tmp-staging-release/look.py").read().split("\nWEB = ")[0])
Q = "amaris-staging-valkey-recovery"
for s in ecs.describe_services(cluster=C, services=[Q, "amaris-staging-singleton-jobs"])["services"]: say(s["serviceName"], s["status"], s["desiredCount"], s["runningCount"])
a = ecs.list_tasks(cluster=C, family=Q, desiredStatus="STOPPED")["taskArns"]
for t in ecs.describe_tasks(cluster=C, tasks=a[:3])["tasks"] if a else []:
    say("STOPPED", t.get("stopCode"), t.get("stoppedReason", "")[:500], [(c.get("exitCode"), c.get("reason", "")[:500]) for c in t["containers"]])
ecr = boto3.client("ecr", region_name=R)
c = ecs.describe_task_definition(taskDefinition=Q)["taskDefinition"]["containerDefinitions"][0]
say("SETUP", {k: c.get(k) for k in ("user", "readonlyRootFilesystem", "essential", "healthCheck", "logConfiguration")})
for d in (c["image"].split("@")[1],):
    r = ecr.batch_get_image(repositoryName="amaris-staging-frontend", imageIds=[{"imageDigest": d}]); say("IMAGE", len(r["images"]), [f["failureCode"] for f in r["failures"]])
say("VALKEY IMAGES", [(i.get("imageTags"), i["imageDigest"], str(i["imagePushedAt"])[:10]) for p in ecr.get_paginator("describe_images").paginate(repositoryName="amaris-staging-frontend") for i in p["imageDetails"] if any("valkey" in t.lower() or "broker" in t.lower() for t in i.get("imageTags", []))])
