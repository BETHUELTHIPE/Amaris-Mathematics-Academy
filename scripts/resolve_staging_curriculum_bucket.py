"""Resolve an existing private staging bucket; never create resources."""
import os
import re

import boto3
from botocore.exceptions import ClientError

from upload_reviewed_curriculum_s3 import ACCOUNT, REGION, guard

PARAMETERS = ("/amaris/staging/math-tutor/curriculum-bucket",
              "/amaris/staging/ai-tutor/curriculum-bucket",
              "/amaris/staging/curriculum/bucket",
              "/amaris/aws-staging/source/AMARIS_MATH_CURRICULUM_BUCKET")
STUDENT_PARAM = "/amaris/staging/math-tutor/s3-bucket"


def parameter(client, name):
    try:
        # These exact parameter names hold bucket identifiers, not credentials.
        value = client.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"].strip()
        if value and not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", value):
            raise RuntimeError("Bucket parameter did not contain a valid bucket name")
        return value
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("ParameterNotFound", "AccessDenied", "AccessDeniedException"):
            return ""
        raise


def has_curriculum_prefix(s3, bucket, prefix="curriculum/v1/"):
    try:
        response = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1,
                                      ExpectedBucketOwner=ACCOUNT)
        return bool(response.get("KeyCount"))
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("AccessDenied", "NoSuchBucket", "403"):
            print(f"Folder probe unavailable: {exc.response['Error']['Code']}")
            return False
        raise


def resolve():
    if os.getenv("AMARIS_LIVE_QA_ENVIRONMENT") != "staging":
        raise RuntimeError("Only staging is permitted")
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    configured = os.getenv("AMARIS_MATH_CURRICULUM_BUCKET", "").strip()
    if configured:
        guard(configured)
        return configured, "configured workflow"
    ssm = boto3.client("ssm", region_name=REGION)
    explicit = {value for name in PARAMETERS if (value := parameter(ssm, name))}
    if len(explicit) > 1:
        raise RuntimeError("Conflicting dedicated curriculum configuration")
    if explicit:
        bucket = explicit.pop()
        guard(bucket)
        return bucket, "dedicated staging SSM parameter"
    # Only an explicit curriculum binding in the named staging ECS service is trusted.
    ecs = boto3.client("ecs", region_name=REGION)
    try:
        services = ecs.describe_services(cluster="amaris-ecs-staging",
                                         services=["amaris-web-staging-stateless"])["services"]
        if services and services[0]["status"] == "ACTIVE":
            task = ecs.describe_task_definition(taskDefinition=services[0]["taskDefinition"])["taskDefinition"]
            explicit = {item["value"] for c in task["containerDefinitions"] if c["name"] == "backend"
                        for item in c.get("environment", []) if item["name"] == "AMARIS_MATH_CURRICULUM_BUCKET"
                        and item.get("value")}
            if len(explicit) == 1:
                bucket = explicit.pop()
                guard(bucket)
                return bucket, "staging ECS curriculum binding"
            if len(explicit) > 1:
                raise RuntimeError("Conflicting ECS curriculum configuration")
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in ("AccessDenied", "AccessDeniedException", "ClusterNotFoundException"):
            raise
    # Existing student bucket is eligible only with a pre-existing curriculum
    # namespace. Never put educational content in a student's personal prefix.
    student_bucket = parameter(ssm, STUDENT_PARAM)
    s3 = boto3.client("s3", region_name=REGION)
    if student_bucket and has_curriculum_prefix(s3, student_bucket):
        guard(student_bucket)
        return student_bucket, "existing AI Tutor bucket with curriculum/v1 prefix"
    # Some installations use a shared private staging media bucket with a
    # curriculum folder rather than a dedicated curriculum-named bucket.
    # Inspect only fixed curriculum prefixes, never enumerate student files.
    try:
        names = [row["Name"] for page in s3.get_paginator("list_buckets").paginate()
                 for row in page["Buckets"]
                 if "amaris" in row["Name"] and
                 re.search(r"(?:^|[-.])stag(?:e|ing)(?:[-.]|$)", row["Name"])]
        print(f"Discovery: {len(names)} academy staging-named buckets visible.")
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in ("AccessDenied", "403"):
            raise
        print("Discovery: bucket listing permission unavailable.")
        names = []
    candidates = []
    dedicated = []
    fixed_prefixes = ("curriculum/v1/", "curriculum/", "Curriculum/", "CAPS/", "caps/",
                      "knowledge-base/", "knowledge_base/", "ai-tutor/curriculum/",
                      "ai-tutor/textbooks/", "math-tutor/curriculum/", "textbooks/", "Textbooks/",
                      "ai_tutor/curriculum/", "AI Tutor/", "AI-Tutor/")
    for index, name in enumerate(sorted(names), 1):
        # Public CI logs must not reveal previously private bucket names or keys.
        role = ("curriculum" if "curriculum" in name or "knowledge-base" in name else
                "media" if "media" in name else "other")
        try:
            guard(name)
        except ClientError as exc:
            print(f"Candidate {index} ({role}): bucket privacy/region check unavailable: {exc.response['Error']['Code']}")
            continue
        except RuntimeError as exc:
            print(f"Candidate {index} ({role}): {exc}")
            continue
        matched = any(has_curriculum_prefix(s3, name, prefix) for prefix in fixed_prefixes)
        if not matched:
            # S3 folder names are case sensitive. Inspect common top-level
            # prefixes only and compare normalized labels; do not log any names.
            try:
                page = s3.list_objects_v2(Bucket=name, Delimiter="/", MaxKeys=100,
                                          ExpectedBucketOwner=ACCOUNT)
                normalized = {re.sub(r"[^a-z0-9]", "", row["Prefix"].lower())
                              for row in page.get("CommonPrefixes", [])}
                matched = bool(normalized & {"curriculum", "caps", "knowledgebase", "textbooks",
                                             "mathematicstextbooks", "aitutorcurriculum"})
                if page.get("IsTruncated") and not matched:
                    print(f"Candidate {index}: top-level folder listing truncated")
            except ClientError as exc:
                print(f"Candidate {index}: prefix listing unavailable: {exc.response['Error']['Code']}")
        print(f"Candidate {index} ({role}): private bucket verified, curriculum folder {'found' if matched else 'not found'}")
        if matched:
            candidates.append(name)
        if role == "curriculum":
            dedicated.append(name)
    print(f"Discovery: {len(candidates)} private staging buckets with curriculum folders; "
          f"{len(dedicated)} explicitly curriculum-named private staging buckets.")
    if len(candidates) == 1:
        return candidates[0], "unique private staging bucket with existing curriculum folder"
    if not candidates and len(dedicated) == 1:
        return dedicated[0], "unique private staging curriculum-named bucket"
    # The academy already uses this exact private staging educational-media
    # bucket (see aws-staging-course-media.yml and the real-S3 announcement QA).
    # Explicit fallback for the requested archive, only when no competing
    # curriculum destination exists. No bucket creation or policy mutation.
    fallback = "amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
    if not candidates and not dedicated and fallback in names:
        guard(fallback)
        return fallback, "existing verified staging educational-media bucket, isolated curriculum/v1 prefix"
    raise RuntimeError("No unique existing staging curriculum bucket/prefix confirmed")


if __name__ == "__main__":
    try:
        bucket, source = resolve()
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as out:
            out.write(f"AMARIS_MATH_CURRICULUM_BUCKET={bucket}\n")
        print(f"PASS: existing private curriculum destination verified via {source}")
    except Exception as exc:
        print(f"BLOCKED: {type(exc).__name__}")
        if isinstance(exc, RuntimeError):
            print(str(exc))
        raise SystemExit(1) from None
