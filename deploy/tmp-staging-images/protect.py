"""TEMPORARY: keep every registry image that a running staging service uses, and list the ones already deleted.
Bethuel approved this on 2026-12-23 at 12:40 UTC. Adds tags and one clean-up rule; deletes nothing itself."""
import json, os, re, time
import boto3
R, C, REPO = "eu-north-1", "amaris-ecs-staging", "amaris-staging-frontend"
ecs, ecr = (boto3.client(n, region_name=R) for n in ("ecs", "ecr"))
say = lambda *a: print("IMG", *(re.sub(r"\b\d{12}\b", "ACCOUNT", str(x)) for x in a), flush=True)
use = {}
for arn in ecs.get_paginator("list_services").paginate(cluster=C).build_full_result()["serviceArns"]:
    s = ecs.describe_services(cluster=C, services=[arn])["services"][0]
    if s["desiredCount"]:
        for c in ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]["containerDefinitions"]:
            if f"/{REPO}@" in c["image"]: use.setdefault(c["image"].split("@")[1], []).append((s["serviceName"], c["name"]))
held = {i["imageDigest"]: i.get("imageTags", []) for p in ecr.get_paginator("describe_images").paginate(repositoryName=REPO) for i in p["imageDetails"]}
for d, who in use.items():
    if d in held and not any(t.startswith("inuse-") for t in held[d]):
        img = ecr.batch_get_image(repositoryName=REPO, imageIds=[{"imageDigest": d}])["images"][0]
        ecr.put_image(repositoryName=REPO, imageManifest=img["imageManifest"], imageManifestMediaType=img["imageManifestMediaType"], imageTag=f"inuse-{who[0][1]}-{d[7:19]}", imageDigest=d)
    say("HELD" if d in held else "MISSING", d[7:19], who)
old = ecr.get_lifecycle_policy(repositoryName=REPO)["lifecyclePolicyText"]
rules = json.loads(old)["rules"]
if not any("inuse-" in r["selection"].get("tagPrefixList", []) for r in rules):
    say("OLD POLICY", old)
    keep = {"rulePriority": 1, "description": "Keep images used by running staging services (tag inuse-*)", "selection": {"tagStatus": "tagged", "tagPrefixList": ["inuse-"], "countType": "imageCountMoreThan", "countNumber": 60}, "action": {"type": "expire"}}
    new = json.dumps({"rules": [keep] + [{**r, "rulePriority": r["rulePriority"] + 1} for r in rules]})
    ecr.start_lifecycle_policy_preview(repositoryName=REPO, lifecyclePolicyText=new)
    for _ in range(40):
        time.sleep(3)
        p = ecr.get_lifecycle_policy_preview(repositoryName=REPO)
        if p["status"] != "IN_PROGRESS": break
    gone = [x["imageDigest"] for x in p.get("previewResults", [])]
    say("PREVIEW", p["status"], "would delete", [d[7:19] for d in gone])
    assert p["status"] == "COMPLETE" and not gone, "the new rules would delete something"
    ecr.put_lifecycle_policy(repositoryName=REPO, lifecyclePolicyText=new)
say("RULES", [(r["rulePriority"], r["selection"].get("tagPrefixList") or r["selection"].get("tagPatternList") or "any", r["selection"]["countNumber"]) for r in json.loads(ecr.get_lifecycle_policy(repositoryName=REPO)["lifecyclePolicyText"])["rules"]])
