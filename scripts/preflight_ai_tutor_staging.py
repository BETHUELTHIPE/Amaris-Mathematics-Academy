"""Staging-only release readback. No deployments, IAM changes, or student data."""
import json
import os
import urllib.request
import urllib.error

import boto3
from botocore.exceptions import ClientError

from upload_reviewed_curriculum_s3 import ACCOUNT, REGION, guard
from index_curriculum_epubs import candidates

CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"


def env_secret(client, name):
    try:
        value = client.get_secret_value(SecretId=name).get("SecretString", "")
        if value.startswith("{"):
            obj = json.loads(value)
            return obj.get("AMARIS_MATH_TUTOR_API_KEY", obj.get("OPENAI_API_KEY", ""))
        return value
    except ClientError as exc:
        print("Dedicated AI secret lookup:", exc.response["Error"]["Code"])
        return ""


def main():
    if os.environ["AMARIS_LIVE_QA_ENVIRONMENT"] != "staging":
        raise RuntimeError("Staging only")
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Wrong AWS account")
    ecs = boto3.client("ecs", region_name=REGION)
    s = ecs.describe_services(cluster=CLUSTER, services=[WEB])["services"][0]
    task = ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
    back = next(c for c in task["containerDefinitions"] if c["name"] == "backend")
    env = {x["name"]: x.get("value", "") for x in back.get("environment", [])}
    secret_names = {x["name"] for x in back.get("secrets", [])}
    flags = ["AMARIS_MATH_TUTOR_ENABLED", "AMARIS_MATH_TOPIC_LESSONS_ENABLED",
             "AMARIS_MATH_ACTIVITY_ENABLED"]
    print("ECS:", json.dumps({"task": task["family"] + ":" + str(task["revision"]),
         "desired": s["desiredCount"], "running": s["runningCount"], "pending": s["pendingCount"],
         "flags": {k: env.get(k, "").lower() == "true" for k in flags},
         "task_role_bound": bool(task.get("taskRoleArn")),
         "curriculum_bucket_bound": bool(env.get("AMARIS_MATH_CURRICULUM_BUCKET") or
                                          "AMARIS_MATH_CURRICULUM_BUCKET" in secret_names),
         "vault_bucket_bound": bool(env.get("AMARIS_MATH_TUTOR_S3_BUCKET") or
                                     "AMARIS_MATH_TUTOR_S3_BUCKET" in secret_names),
         "provider_secret_bound": bool(secret_names & {"AMARIS_MATH_TUTOR_API_KEY", "OPENAI_API_KEY"}),
         "speech_model_bound": bool(env.get("AMARIS_MATH_TUTOR_SPEECH_MODEL"))}))
    bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
    client = guard(bucket)
    scopes = sorted({row["object_key"].split("/textbooks/",1)[0] for row in candidates()})
    candidate_count, manifest_count = 0, 0
    for scope in scopes:
        prefix = scope + "/candidate-index/inventory/"
        if client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1,
                                  ExpectedBucketOwner=ACCOUNT).get("KeyCount"):
            candidate_count += 1
        try:
            client.head_object(Bucket=bucket, Key=scope + "/manifest.json", ExpectedBucketOwner=ACCOUNT)
            manifest_count += 1
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in ("404", "NoSuchKey", "NotFound"):
                raise
    print("CURRICULUM:", json.dumps({"candidate_scopes": candidate_count, "expected_candidate_scopes": len(scopes),
                                     "published_manifests_present": manifest_count,
                                     "manifest_hashes_bound": bool(env.get("AMARIS_MATH_CURRICULUM_MANIFEST_HASHES") or
                                                                   "AMARIS_MATH_CURRICULUM_MANIFEST_HASHES" in secret_names)}))
    key = os.environ.get("QA_MATH_PROVIDER_KEY", "").strip()
    if not key:
        key = env_secret(boto3.client("secretsmanager", region_name=REGION),
                         "amaris/staging/math-tutor/openai-api-key").strip()
    if not key:
        print("PROVIDER: BLOCKED no dedicated staging key available")
    else:
        # Single tiny original arithmetic question. No personal or textbook data.
        payload = json.dumps({"model": env.get("AMARIS_MATH_TUTOR_MODEL", "gpt-5-mini"),
                              "input": "Return only the number that equals 17 plus 25.",
                              "max_output_tokens": 256, "store": False}).encode()
        req = urllib.request.Request("https://api.openai.com/v1/responses", data=payload,
                                     headers={"Authorization": "Bearer " + key,
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=45) as response:
                data = json.load(response)
            answer = "".join(c.get("text", "") for item in data.get("output", [])
                             for c in item.get("content", []) if c.get("type") == "output_text")
            print("PROVIDER:", "PASS arithmetic canary" if answer.strip().strip(".") == "42" else
                  "BLOCKED unexpected or incomplete response")
        except urllib.error.HTTPError as exc:
            try:
                code = json.loads(exc.read(8192)).get("error", {}).get("code")
            except Exception:
                code = None
            print("PROVIDER: BLOCKED", exc.code, code if code in
                  {"insufficient_quota", "credit_balance_exhausted", "invalid_api_key", "model_not_found",
                   "rate_limit_exceeded"} else "provider_error")
    print("READ_ONLY_COMPLETE: no ECS or IAM mutations. Candidate files are not active releases.")


if __name__ == "__main__":
    main()
