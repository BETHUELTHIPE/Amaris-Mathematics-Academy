"""TEMPORARY, look-only: which registry images are in use, and which the clean-up rules would delete."""
exec(open("deploy/tmp-staging-release/look.py").read().split("\nWEB = ")[0])
ecr = boto3.client("ecr", region_name=R)
use = {}
for a in ecs.get_paginator("list_services").paginate(cluster=C).build_full_result()["serviceArns"]:
    s = ecs.describe_services(cluster=C, services=[a])["services"][0]
    for c in ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]["containerDefinitions"]:
        use.setdefault(c["image"].split("/")[-1], []).append(f'{s["serviceName"]}({s["runningCount"]}/{s["desiredCount"]}):{c["name"]}')
for k, v in use.items(): say("USED", k, v)
repo = "amaris-staging-frontend"
for i in sorted((i for p in ecr.get_paginator("describe_images").paginate(repositoryName=repo) for i in p["imageDetails"]), key=lambda i: i["imagePushedAt"], reverse=True):
    say("HELD", str(i["imagePushedAt"])[:16], i["imageDigest"][7:19], i.get("imageTags"), round(i["imageSizeInBytes"] / 1e6), "MB")
