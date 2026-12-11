"""Clean only the test's random namespace, including exact S3 versions."""
import os
import re
import sys

import boto3

bucket = os.environ["ACADEMY_MEDIA_BUCKET"]
assert bucket == "amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
root = os.environ["QA_ROOT"]
run_id = os.environ["GITHUB_RUN_ID"]
attempt = os.environ["GITHUB_RUN_ATTEMPT"]
assert run_id.isdecimal() and attempt.isdecimal()
assert re.fullmatch(rf"marketing/announcements/aws-v1/_verification/{run_id}-{attempt}-[0-9a-f]{{24}}/", root)
s = boto3.client("s3")
caller = boto3.client("sts").get_caller_identity()
assert caller["Account"] == "110156539003"


def versions():
    pages = s.get_paginator("list_object_versions").paginate(Bucket=bucket, Prefix=root)
    found = []
    for page in pages:
        for kind in ("Versions", "DeleteMarkers"):
            for row in page.get(kind, []):
                key = row["Key"]
                assert key.startswith(root) and re.fullmatch(
                    r"[0-9a-f]{32}\.(png|webm|pdf)", key.removeprefix(root)
                ), "unexpected object; refusing to delete"
                found.append((key, row["VersionId"]))
    return found


if sys.argv[1] == "preflight":
    assert s.get_bucket_versioning(Bucket=bucket)["Status"] == "Enabled"
    assert not s.get_bucket_policy_status(Bucket=bucket)["PolicyStatus"]["IsPublic"]
    assert all(s.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"].values())
    assert not versions()
    iam = boto3.client("iam")
    principal = caller["Arn"]
    if ":assumed-role/" in principal:
        principal = iam.get_role(RoleName=principal.split(":assumed-role/", 1)[1].split("/", 1)[0])["Role"]["Arn"]
    decisions = iam.simulate_principal_policy(
        PolicySourceArn=principal, ActionNames=["s3:PutObject", "s3:GetObject", "s3:DeleteObjectVersion"],
        ResourceArns=[f"arn:aws:s3:::{bucket}/{root}{'0' * 32}.webm"],
        ContextEntries=[
            {"ContextKeyName": "aws:RequestedRegion", "ContextKeyType": "string", "ContextKeyValues": ["eu-north-1"]},
            {"ContextKeyName": "aws:SecureTransport", "ContextKeyType": "boolean", "ContextKeyValues": ["true"]},
            {"ContextKeyName": "s3:x-amz-server-side-encryption", "ContextKeyType": "string", "ContextKeyValues": ["AES256"]},
        ],
    )["EvaluationResults"]
    assert len(decisions) == 3 and all(row["EvalDecision"] == "allowed" for row in decisions)
    print("Private, versioned staging bucket and exact-version cleanup access verified.")
elif sys.argv[1] == "cleanup":
    found = versions()
    for key, version in found:
        s.delete_object(Bucket=bucket, Key=key, VersionId=version)
    assert not versions()
    print(f"Removed {len(found)} exact test object versions; zero remain.")
else:
    raise ValueError("expected preflight or cleanup")
