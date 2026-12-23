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
            return next((obj[k] for k in ("AMARIS_MATH_TUTOR_API_KEY", "OPENAI_API_KEY",
                                          "AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY") if obj.get(k)), "")
        return value
    except ClientError as exc:
        print("Dedicated AI secret lookup:", exc.response["Error"]["Code"])
        return ""


def claude_ready(key, models):
    """Ask each Claude model one small question. Never log keys or provider messages."""
    ready = bool(key)
    if not key:
        print("CLAUDE: BLOCKED no dedicated staging key available")
    for model in models if key else ():
        payload = json.dumps({"model": model, "max_tokens": 1024, "output_config": {"effort": "low"},
                              "messages": [{"role": "user",
                                            "content": "Return only the number that equals 17 plus 25."}]}).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=payload, headers={
            "Authorization": "Bearer " + key, "anthropic-version": "2026-10-21", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=45) as response:
                data = json.load(response)
            answer = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
            passed = answer.strip().strip(".") == "42"
            print("CLAUDE:", model, "PASS arithmetic canary" if passed else "BLOCKED unexpected response")
        except urllib.error.HTTPError as exc:
            passed = False
            print("CLAUDE: BLOCKED", model, exc.code)
        except OSError:
            passed = False
            print("CLAUDE: BLOCKED", model, "no connection")
        ready = ready and passed
    return ready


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
    provider_ok = False
    if not key:
        print("PROVIDER: BLOCKED no dedicated staging key available")
    else:
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        preferred = (env.get("AMARIS_MATH_TUTOR_MODEL", "gpt-5-mini"), "gpt-5-mini",
                     "gpt-4.1-mini", "gpt-4o-mini", "gpt-4.1", "gpt-4o", "gpt-5-nano")
        # Query capabilities with the same authorized key; no logging of
        # organization-specific or fine-tuned model IDs.
        try:
            req = urllib.request.Request("https://api.openai.com/v1/models", headers=headers)
            with urllib.request.urlopen(req, timeout=25) as response:
                available = {row["id"] for row in json.load(response).get("data", [])}
        except urllib.error.HTTPError as exc:
            print("MODEL DISCOVERY: BLOCKED", exc.code)
            available = set()
        options = [name for name in dict.fromkeys(preferred) if name in available]
        print("MODEL DISCOVERY: allowed standard candidates", json.dumps(options))
        for model in options[:2]:
            payload = json.dumps({"model": model,
                                  "input": "Return only the number that equals 17 plus 25.",
                                  "max_output_tokens": 256, "store": False}).encode()
            req = urllib.request.Request("https://api.openai.com/v1/responses", data=payload, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=45) as response:
                    data = json.load(response)
                answer = "".join(c.get("text", "") for item in data.get("output", [])
                                 for c in item.get("content", []) if c.get("type") == "output_text")
                provider_ok = answer.strip().strip(".") == "42"
                print("PROVIDER:", model, "PASS arithmetic canary" if provider_ok else
                      "BLOCKED unexpected or incomplete response")
                if provider_ok:
                    break
            except urllib.error.HTTPError as exc:
                try:
                    code = json.loads(exc.read(8192)).get("error", {}).get("code")
                except Exception:
                    code = None
                print("PROVIDER: BLOCKED", model, exc.code, code if code in
                      {"insufficient_quota", "credit_balance_exhausted", "invalid_api_key", "model_not_found",
                       "rate_limit_exceeded"} else "provider_error")
                if exc.code in (401, 429):
                    break
    claude_key = os.environ.get("QA_MATH_CLAUDE_KEY", "").strip() or env_secret(
        boto3.client("secretsmanager", region_name=REGION), "amaris/staging/math-tutor/anthropic-api-key").strip()
    claude_ok = claude_ready(claude_key, (env.get("AMARIS_MATH_TUTOR_CLAUDE_MODEL", "claude-sonnet-5-6"),
                                          env.get("AMARIS_MATH_TUTOR_CLAUDE_EXPERT_MODEL", "claude-opus-5-6")))
    # No deployment or flag switch may follow a failed prerequisite.
    blockers = []
    if not claude_ok:
        blockers.append("live Claude provider")
    if "AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY" not in secret_names:
        blockers.append("Claude ECS secret binding")
    if not provider_ok:
        blockers.append("live AI provider")
    if not manifest_count:
        blockers.append("approved topic manifests")
    if not (env.get("AMARIS_MATH_CURRICULUM_MANIFEST_HASHES") or "AMARIS_MATH_CURRICULUM_MANIFEST_HASHES" in secret_names):
        blockers.append("release hash binding")
    if not (env.get("AMARIS_MATH_TUTOR_S3_BUCKET") or "AMARIS_MATH_TUTOR_S3_BUCKET" in secret_names):
        blockers.append("private lesson vault binding")
    if not (secret_names & {"AMARIS_MATH_TUTOR_API_KEY", "OPENAI_API_KEY"}):
        blockers.append("ECS secret binding")
    if not env.get("AMARIS_MATH_TUTOR_SPEECH_MODEL"):
        blockers.append("speech configuration")
    print("ACTIVATION GATE:", json.dumps({"passed": not blockers, "blockers": blockers}))
    if blockers:
        raise SystemExit(1)
    print("READ_ONLY_COMPLETE: no ECS or IAM mutations. Candidate files are not active releases.")


if __name__ == "__main__":
    main()
