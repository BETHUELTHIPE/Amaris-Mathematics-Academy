"""Pure, staging-only ECS storage wiring for the AI Tutor. Does not call AWS."""

from copy import deepcopy
import re

REGION = "eu-north-1"
ACCOUNT = "110156539003"
FAMILY = "amaris-ecs-staging-alb-web"
PARAMETER = "/amaris/staging/math-tutor/s3-bucket"
PARAMETER_ARN = f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter{PARAMETER}"
TASK_ARN = re.compile(rf"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{FAMILY}:[1-9][0-9]*")
BUCKET_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
INPUT_BUCKET = "AMARIS_HOMEWORK_S3_BUCKET"
AI_BUCKET = "AMARIS_MATH_TUTOR_S3_BUCKET"
AI_REGION = "AMARIS_MATH_TUTOR_S3_REGION"
FLAGS = {
    "AMARIS_MATH_TUTOR_ENABLED",
    "AMARIS_MATH_ACTIVITY_ENABLED",
    "AMARIS_MATH_TUTOR_PRESENCE_ENABLED",
    "AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED",
    "AMARIS_MATH_GUARDIAN_REPORTS_ENABLED",
}
INACTIVE = {"", "false", "0", "no", "off"}


class StorageConfigError(ValueError):
    pass


def keyed(entries, field):
    out = {}
    for row in entries:
        name = row.get("name")
        if not isinstance(name, str) or not name or name in out or not isinstance(row.get(field), str):
            raise StorageConfigError("ECS container configuration contains invalid or duplicate entries.")
        out[name] = row[field]
    return out


def with_staging_storage(task_definition, parameter):
    """Project the two storage settings onto a copy of the staging task description.

    The returned object is a preview, not an ECS registration payload. Do not
    log the full description: it may include unrelated runtime config.
    """
    arn = task_definition.get("taskDefinitionArn", "")
    if not isinstance(arn, str) or not TASK_ARN.fullmatch(arn) or task_definition.get("family") != FAMILY:
        raise StorageConfigError("Not the approved staging web task.")
    if parameter.get("Name") != PARAMETER or parameter.get("ARN") != PARAMETER_ARN or parameter.get("Type") != "String":
        raise StorageConfigError("Wrong staging bucket parameter.")
    bucket = parameter.get("Value")
    if not isinstance(bucket, str) or not BUCKET_NAME.fullmatch(bucket) or ".." in bucket:
        raise StorageConfigError("Invalid staging bucket name.")
    candidate = deepcopy(task_definition)
    backends = [row for row in candidate.get("containerDefinitions", []) if row.get("name") == "backend"]
    if len(backends) != 1:
        raise StorageConfigError("Expected exactly one staging backend container.")
    backend = backends[0]
    env = keyed(backend.get("environment", []), "value")
    secrets = keyed(backend.get("secrets", []), "valueFrom")
    if env.get(INPUT_BUCKET) != bucket or INPUT_BUCKET in secrets:
        raise StorageConfigError("The saved bucket must match the existing private student bucket.")
    if env.get("AMARIS_HOMEWORK_S3_REGION", REGION) != REGION:
        raise StorageConfigError("Student and Classroom storage must be in the approved staging region.")
    if (FLAGS & secrets.keys()) or any(env.get(flag, "").strip().lower() not in INACTIVE for flag in FLAGS):
        raise StorageConfigError("This storage-only candidate cannot enable Classroom features.")
    wanted = {AI_BUCKET: bucket, AI_REGION: REGION}
    for name, value in wanted.items():
        if name in secrets or (name in env and env[name] != value):
            raise StorageConfigError("The candidate already has conflicting AI Tutor storage configuration.")
        if name not in env:
            backend.setdefault("environment", []).append({"name": name, "value": value})
    return candidate
