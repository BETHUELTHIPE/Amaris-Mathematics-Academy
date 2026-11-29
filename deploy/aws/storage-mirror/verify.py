"""Prepare and verify each environment's independent S3 recovery copy."""

import argparse
import hashlib
import json
import os
from base64 import b64encode
from contextlib import closing
from dataclasses import dataclass

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from mirror import MANIFEST, source_client

ACCOUNT = "110156539003"
REGION = "eu-north-1"


@dataclass(frozen=True)
class Target:
    environment: str
    project: str
    source_region: str
    students: str
    admin: str

    @property
    def source_buckets(self):
        return {
            "students": self.students,
            "tutors": "amaris-tutor-files",
            "django-admin": self.admin,
        }

    @property
    def function(self):
        return f"amaris-{self.environment}-storage-mirror"

    @property
    def bucket(self):
        return f"{self.function}-{ACCOUNT}-{REGION}"

    @property
    def parameter(self):
        return f"/amaris/aws-{self.environment}/storage-mirror/source"


TARGETS = {
    "staging": Target(
        "staging",
        "atyhhjwwxgzeurnwayay",
        "eu-west-1",
        "amaris-staging-students",
        "amaris-staging-admin",
    ),
    "production": Target(
        "production",
        "epkcuseloinygkakxxdu",
        "us-east-1",
        "Amaris Mathematics Academy",
        "amaris-cms-files",
    ),
}


def staging_credentials(ssm, target):
    backend = ssm.get_parameter(
        Name="/amaris/aws-staging/backend", WithDecryption=True
    )["Parameter"]
    settings = dict(
        line.split("=", 1)
        for line in backend["Value"].splitlines()
        if line.startswith("SUPABASE_S3_") and "=" in line
    )
    if (
        settings.get("SUPABASE_S3_REGION") != target.source_region
        or settings.get("SUPABASE_S3_ENDPOINT_URL")
        != f"https://{target.project}.storage.supabase.co/storage/v1/s3"
        or settings.get("SUPABASE_S3_ADMIN_BUCKET") != target.admin
        or settings.get("SUPABASE_S3_STUDENT_BUCKET") != target.students
        or not settings.get("SUPABASE_S3_ACCESS_KEY_ID")
        or not settings.get("SUPABASE_S3_SECRET_ACCESS_KEY")
    ):
        raise ValueError(
            "AWS staging storage configuration is incomplete or points at a different project."
        )
    return {
        "access_key": settings["SUPABASE_S3_ACCESS_KEY_ID"],
        "secret_key": settings["SUPABASE_S3_SECRET_ACCESS_KEY"],
    }


def prepare_credentials(session, target):
    ssm = session.client("ssm")
    if target.environment == "staging":
        credentials = staging_credentials(ssm, target)
    else:
        credentials = {
            "access_key": os.environ.get("SUPABASE_STORAGE_S3_ACCESS_KEY_ID", ""),
            "secret_key": os.environ.get("SUPABASE_STORAGE_S3_SECRET_ACCESS_KEY", ""),
        }
        if not all(credentials.values()):
            raise ValueError(
                "The protected production Supabase S3 credentials are unavailable."
            )
        source = source_client(target.project, target.source_region, credentials)
        for bucket in target.source_buckets.values():
            source.list_objects_v2(Bucket=bucket, MaxKeys=1)
    desired = json.dumps(credentials, sort_keys=True)
    try:
        existing = ssm.get_parameter(Name=target.parameter, WithDecryption=True)[
            "Parameter"
        ]
    except ssm.exceptions.ParameterNotFound:
        ssm.put_parameter(
            Name=target.parameter, Type="SecureString", Tier="Standard", Value=desired
        )
    else:
        if existing["Type"] != "SecureString":
            raise ValueError(
                "The existing mirror credential parameter is not encrypted."
            )
        if existing["Value"] != desired:
            ssm.put_parameter(
                Name=target.parameter,
                Type="SecureString",
                Tier="Standard",
                Value=desired,
                Overwrite=True,
            )
    print(f"Verified the {target.environment} Supabase configuration for the mirror.")


def check_bucket(s3, bucket):
    if s3.get_bucket_versioning(Bucket=bucket)["Status"] != "Enabled":
        raise ValueError("AWS S3 versioning is not enabled.")
    if not all(
        s3.get_public_access_block(Bucket=bucket)[
            "PublicAccessBlockConfiguration"
        ].values()
    ):
        raise ValueError("AWS S3 public access is not fully blocked.")
    rules = s3.get_bucket_encryption(Bucket=bucket)[
        "ServerSideEncryptionConfiguration"
    ]["Rules"]
    if (
        not rules
        or rules[0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] != "AES256"
    ):
        raise ValueError("The mirror does not have the expected default encryption.")


def invoke(session, function):
    client = session.client(
        "lambda",
        config=Config(
            connect_timeout=5, read_timeout=610, retries={"total_max_attempts": 1}
        ),
    )
    result = client.invoke(FunctionName=function, InvocationType="RequestResponse")
    with closing(result["Payload"]) as payload:
        report = json.load(payload)
    if result.get("FunctionError"):
        # The function sanitizes its error, but report keys and content are never logged here.
        raise ValueError(report.get("errorMessage", "The mirror invocation failed."))
    if report.get("status") != "ok":
        raise ValueError("The mirror did not complete a scan.")
    return report


def verify(session, target):
    s3 = session.client("s3")
    check_bucket(s3, target.bucket)
    invoke(session, target.function)
    second = invoke(session, target.function)
    if second["copied"] != 0:
        # A source may be edited during verification. Recheck once for a stable inventory.
        second = invoke(session, target.function)
    if second["copied"] != 0:
        raise ValueError("A stable repeat scan did not confirm idempotency.")
    saved_manifest = s3.get_object(Bucket=target.bucket, Key=MANIFEST)
    with closing(saved_manifest["Body"]) as manifest_body:
        manifest = json.load(manifest_body)
    if (
        manifest["source_project"] != target.project
        or manifest["buckets"] != target.source_buckets
    ):
        raise ValueError("Restore manifest references an unexpected source.")
    if saved_manifest.get("VersionId") in (None, "null"):
        raise ValueError("The restore manifest is not versioned.")
    for folder, recorded_count in second["counts"].items():
        s3.head_object(Bucket=target.bucket, Key=f"{folder}/")
        objects = manifest["folders"][folder]
        if len(objects) != recorded_count:
            raise ValueError("The restore manifest and copy counts differ.")
        for key, entry in objects.items():
            obj = s3.get_object(
                Bucket=target.bucket,
                Key=f"{folder}/{key}",
                VersionId=entry["version_id"],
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
    parser.add_argument("--environment", choices=tuple(TARGETS), default="staging")
    args = parser.parse_args()
    target = TARGETS[args.environment]
    session = boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise SystemExit("Wrong AWS account for the storage mirror.")
    try:
        if args.action == "prepare":
            prepare_credentials(session, target)
        elif args.action == "verify":
            verify(session, target)
        else:
            rule = session.client("events").describe_rule(Name=target.function)
            if (
                rule["State"] != "ENABLED"
                or rule["ScheduleExpression"] != "rate(1 hour)"
            ):
                raise ValueError("The hourly mirror schedule is not active.")
            print("PASS AWS EventBridge hourly schedule is enabled.")
    except ClientError as exc:
        raise SystemExit(
            f"AWS storage mirror validation failed ({exc.operation_name}, {exc.response['Error']['Code']})."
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
            "AWS storage mirror validation failed because required response fields were unavailable."
        ) from None


if __name__ == "__main__":
    main()
