"""Keep the staging Library release and its tested rollback pair pullable."""

import json
import time

import boto3

from deploy import ACCOUNT, ECR, IMAGES, REGION
from rollout import ROLLBACK_TAGS


def preview(registry, location, document):
    registry.start_lifecycle_policy_preview(**location, lifecyclePolicyText=json.dumps(document))
    for _ in range(45):
        pages = list(registry.get_paginator("get_lifecycle_policy_preview").paginate(**location))
        status = pages[0]["status"]
        if status == "COMPLETE":
            if json.loads(pages[0]["lifecyclePolicyText"]) != document:
                raise RuntimeError("The staging lifecycle preview changed")
            return {item["imageDigest"] for page in pages for item in page.get("previewResults", [])
                    if item.get("action", {}).get("type") == "EXPIRE"}
        if status != "IN_PROGRESS":
            raise RuntimeError(f"Staging ECR preview returned {status}")
        time.sleep(3)
    raise TimeoutError("Staging lifecycle preview")


def main():
    session = boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    registry = session.client("ecr")
    location = {"registryId": ACCOUNT, "repositoryName": ECR}
    old = json.loads(registry.get_lifecycle_policy(**location)["lifecyclePolicyText"])
    catch_all, = [rule for rule in old["rules"] if rule["selection"]["tagStatus"] == "any"]
    if (catch_all["selection"] != {"tagStatus": "any", "countType": "imageCountMoreThan", "countNumber": 5}
            or catch_all["action"] != {"type": "expire"}):
        raise RuntimeError("The shared staging cleanup rule has changed")

    release_tags = {tag for tag, _ in IMAGES.values()}
    rollback_tags = set(ROLLBACK_TAGS.values())
    guarded = {}
    for rule in old["rules"]:
        if rule is catch_all:
            continue
        selection = rule["selection"]
        tag, = selection.get("tagPatternList", ())
        if (tag not in rollback_tags | release_tags or selection != {
            "tagStatus": "tagged", "tagPatternList": [tag], "countType": "imageCountMoreThan", "countNumber": 1,
        } or rule["action"] != {"type": "expire"} or tag in guarded):
            raise RuntimeError("Unexpected tagged rule in the shared staging cleanup policy")
        guarded[tag] = rule
    if not rollback_tags.issubset(guarded):
        raise RuntimeError("The tested rollback pair must retain both exact-tag protections")

    def inventory():
        return {image["imageDigest"]: tuple(sorted(image.get("imageTags", ())))
                for page in registry.get_paginator("describe_images").paginate(**location)
                for image in page.get("imageDetails", [])}

    initial = inventory()
    protected = {digest for digest, tags in initial.items() if (rollback_tags | release_tags).intersection(tags)}
    if len(protected) != 4:
        raise RuntimeError("Could not confirm the four distinct staging rollback and candidate images")
    for tag, digest in IMAGES.values():
        if tag not in initial.get(digest, ()):
            raise RuntimeError("The rebuilt candidate tag does not match its tested digest")

    if release_tags.issubset(guarded):
        print("STAGING_RELEASE_RETENTION_VERIFIED tags=4", flush=True)
        return
    rules = []
    for i, tag in enumerate(sorted(rollback_tags | release_tags), start=1):
        rules.append({
            "rulePriority": i,
            "description": "Protect one verified staging Library image by its exact tag",
            "selection": {
                "tagStatus": "tagged", "tagPatternList": [tag],
                "countType": "imageCountMoreThan", "countNumber": 1,
            },
            "action": {"type": "expire"},
        })
    proposal = {"rules": rules + [{**catch_all, "rulePriority": 5}]}
    original_expirations = preview(registry, location, old)
    proposed_expirations = preview(registry, location, proposal)
    if (protected & proposed_expirations) or (proposed_expirations - original_expirations):
        raise RuntimeError("The retention preview would expire a protected image or add another expiration")
    if inventory() != initial or json.loads(registry.get_lifecycle_policy(**location)["lifecyclePolicyText"]) != old:
        raise RuntimeError("Staging ECR inventory changed during the retention preview")
    registry.put_lifecycle_policy(**location, lifecyclePolicyText=json.dumps(proposal))
    if json.loads(registry.get_lifecycle_policy(**location)["lifecyclePolicyText"]) != proposal:
        raise RuntimeError("The staging registry did not return the reviewed retention policy")
    print("STAGING_RELEASE_RETENTION_VERIFIED tags=4 additional_expirations=0", flush=True)


if __name__ == "__main__":
    main()
