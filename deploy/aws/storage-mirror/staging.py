"""Stage-only setup and byte-for-byte verification of the S3 recovery copy."""

import argparse
import hashlib
import json
from base64 import b64encode
from contextlib import closing

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ACCOUNT = "110156539003"
REGION = "eu-north-1"
PROJECT = "atyhhjwwxgzeurnwayay"
SOURCE_ENDPOINT = f"https://{PROJECT}.storage.supabase.co/storage/v1/s3"
SOURCE_BUCKETS = {
    "students": "amaris-staging-students",
    "tutors": "amaris-tutor-files",
    "django-admin": "amaris-staging-admin",
}
FUNCTION = "amaris-staging-storage-mirror"
BUCKET = f"{FUNCTION}-{ACCOUNT}-{REGION}"
MIRROR_SECRET = "/amaris/aws-staging/storage-mirror/source"
MANIFEST = "manifests/current.json"


def prepare_credentials(session):
    ssm = session.client("ssm")
    backend = ssm.get_parameter(
        Name="/amaris/aws-staging/backend", WithDecryption=True
    )["Parameter"]
    settings = dict(
        line.split("=", 1)
        for line in backend["Value"].splitlines()
        if line.startswith("SUPABASE_S3_") and "=" in line
    )
    if (
        settings.get("SUPABASE_S3_REGION") != "eu-west-1"
        or settings.get("SUPABASE_S3_ENDPOINT_URL") != SOURCE_ENDPOINT
        or settings.get("SUPABASE_S3_ADMIN_BUCKET") != SOURCE_BUCKETS["django-admin"]
        or settings.get("SUPABASE_S3_STUDENT_BUCKET") != SOURCE_BUCKETS["students"]
        or not settings.get("SUPABASE_S3_ACCESS_KEY_ID")
        or not settings.get("SUPABASE_S3_SECRET_ACCESS_KEY")
    ):
        raise ValueError(
            "AWS staging storage configuration is incomplete or points at a different project."
        )
    desired = json.dumps(
        {
            "access_key": settings["SUPABASE_S3_ACCESS_KEY_ID"],
            "secret_key": settings["SUPABASE_S3_SECRET_ACCESS_KEY"],
        },
        sort_keys=True,
    )
    try:
        existing = ssm.get_parameter(Name=MIRROR_SECRET, WithDecryption=True)[
            "Parameter"
        ]
    except ssm.exceptions.ParameterNotFound:
        ssm.put_parameter(
            Name=MIRROR_SECRET, Type="SecureString", Tier="Standard", Value=desired
        )
    else:
        if existing["Type"] != "SecureString":
            raise ValueError(
                "The existing mirror credential parameter is not encrypted."
            )
        if existing["Value"] != desired:
            ssm.put_parameter(
                Name=MIRROR_SECRET,
                Type="SecureString",
                Tier="Standard",
                Value=desired,
                Overwrite=True,
            )
    print("Verified the staging Supabase configuration for the mirror.")


def check_bucket(s3):
    if s3.get_bucket_versioning(Bucket=BUCKET)["Status"] != "Enabled":
        raise ValueError("AWS S3 versioning is not enabled.")
    if not all(
        s3.get_public_access_block(Bucket=BUCKET)[
            "PublicAccessBlockConfiguration"
        ].values()
    ):
        raise ValueError("AWS S3 public access is not fully blocked.")
    rules = s3.get_bucket_encryption(Bucket=BUCKET)[
        "ServerSideEncryptionConfiguration"
    ]["Rules"]
    if (
        not rules
        or rules[0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] != "AES256"
    ):
        raise ValueError("The mirror does not have the expected default encryption.")


def invoke(session):
    client = session.client(
        "lambda",
        config=Config(
            connect_timeout=5, read_timeout=610, retries={"total_max_attempts": 1}
        ),
    )
    result = client.invoke(FunctionName=FUNCTION, InvocationType="RequestResponse")
    with closing(result["Payload"]) as payload:
        report = json.load(payload)
    if result.get("FunctionError"):
        # The function sanitizes its error, but report keys and content are never logged here.
        raise ValueError(report.get("errorMessage", "The mirror invocation failed."))
    if report.get("status") != "ok":
        raise ValueError("The mirror did not complete a scan.")
    return report


def verify(session):
    s3 = session.client("s3")
    check_bucket(s3)
    first = invoke(session)
    second = invoke(session)
    if first["counts"] == second["counts"] and second["copied"] != 0:
        # A source may be edited during verification. Recheck once for a stable inventory.
        second = invoke(session)
    if second["copied"] != 0:
        raise ValueError("A stable repeat scan did not confirm idempotency.")
    saved_manifest = s3.get_object(Bucket=BUCKET, Key=MANIFEST)
    with closing(saved_manifest["Body"]) as manifest_body:
        manifest = json.load(manifest_body)
    if manifest["source_project"] != PROJECT or manifest["buckets"] != SOURCE_BUCKETS:
        raise ValueError("Restore manifest references an unexpected source.")
    if saved_manifest.get("VersionId") in (None, "null"):
        raise ValueError("The restore manifest is not versioned.")
    for folder, recorded_count in second["counts"].items():
        s3.head_object(Bucket=BUCKET, Key=f"{folder}/")
        objects = manifest["folders"][folder]
        if len(objects) != recorded_count:
            raise ValueError("The restore manifest and copy counts differ.")
        for key, entry in objects.items():
            obj = s3.get_object(
                Bucket=BUCKET, Key=f"{folder}/{key}", VersionId=entry["version_id"]
            )
            digest = hashlib.sha256()
            length = 0
            with closing(obj["Body"]) as stream:
                for data in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(data)
                    length += len(data)
            if (
                b64encode(digest.digest()).decode("ascii") != entry["sha256"]
                or length != entry["bytes"]
            ):
                raise ValueError(
                    "Download of an exact S3 version did not match the restore manifest."
                )
        print(
            f"PASS {folder}: {recorded_count} existing files independently verified by S3 version and checksum."
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "verify", "schedule"))
    selected = parser.parse_args().action
    session = boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise SystemExit("Wrong AWS account for the staging mirror.")
    try:
        if selected == "prepare":
            prepare_credentials(session)
        elif selected == "verify":
            verify(session)
        else:
            rule = session.client("events").describe_rule(Name=FUNCTION)
            if (
                rule["State"] != "ENABLED"
                or rule["ScheduleExpression"] != "rate(1 hour)"
            ):
                raise ValueError("The hourly mirror schedule is not active.")
            print("PASS AWS EventBridge hourly schedule is enabled.")
    except ClientError as exc:
        raise SystemExit(
            f"AWS staging mirror validation failed ({exc.operation_name}, {exc.response['Error']['Code']})."
        ) from None
    except (KeyError, ValueError) as exc:
        if (
            isinstance(exc, ValueError)
            and exc.args
            and isinstance(exc.args[0], str)
            and len(exc.args[0]) < 200
        ):
            raise SystemExit(exc.args[0]) from None
        raise SystemExit(
            "AWS staging mirror validation failed because required response fields were unavailable."
        ) from None


if __name__ == "__main__":
    main()
