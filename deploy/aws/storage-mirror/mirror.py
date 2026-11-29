"""Copy private Supabase objects into an independently recoverable AWS S3 bucket."""

import base64
import hashlib
import json
import os
import tempfile
import time
from contextlib import closing

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from botocore.handlers import validate_bucket_name

FOLDERS = ("students", "tutors", "django-admin")
MANIFEST = "manifests/current.json"
LEASE = "manifests/lease.json"
CHUNK_SIZE = 1024 * 1024
MAX_OBJECT_SIZE = 480 * CHUNK_SIZE
MISSING = {"404", "NoSuchKey", "NotFound"}
CONTENTION = {"409", "412", "ConditionalRequestConflict", "PreconditionFailed"}


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def sha256_b64(value):
    return base64.b64encode(hashlib.sha256(value).digest()).decode("ascii")


def head(client, bucket, key):
    try:
        return client.head_object(Bucket=bucket, Key=key, ChecksumMode="ENABLED")
    except ClientError as exc:
        if exc.response["Error"]["Code"] in MISSING:
            return {}
        raise


def acquire_lease(destination, bucket):
    current = head(destination, bucket, LEASE)
    now = int(time.time())
    if int(current.get("Metadata", {}).get("expires-at", "0")) > now:
        return None
    condition = {"IfMatch": current["ETag"]} if current else {"IfNoneMatch": "*"}
    # Longer than Lambda's hard timeout. A timed-out invocation cannot overlap its successor.
    expiry = str(now + 900)
    try:
        return destination.put_object(
            Bucket=bucket,
            Key=LEASE,
            Body=expiry.encode(),
            Metadata={"expires-at": expiry},
            **condition,
        )["ETag"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] in CONTENTION:
            return None
        raise


def copy_object(source, source_bucket, destination, bucket, folder, item):
    key = item["Key"]
    destination_key = f"{folder}/{key}"
    size = item["Size"]
    if len(destination_key.encode()) > 1024 or not 0 <= size <= MAX_OBJECT_SIZE:
        raise ValueError("Source object exceeds the mirror's key or file size limit.")
    fingerprint = sha256_b64(
        encoded([item["ETag"], item["LastModified"].isoformat(), size])
    )
    current = head(destination, bucket, destination_key)
    checksum = current.get("ChecksumSHA256")
    if (
        current.get("ContentLength") == size
        and current.get("Metadata", {}).get("source-fingerprint") == fingerprint
        and current.get("VersionId") not in (None, "null")
        and checksum
    ):
        return record(current["VersionId"], checksum, size), False

    remote = source.get_object(Bucket=source_bucket, Key=key, IfMatch=item["ETag"])
    digest = hashlib.sha256()
    with closing(remote["Body"]) as stream, tempfile.TemporaryFile() as file:
        if remote.get("ETag") != item["ETag"] or remote["ContentLength"] != size:
            raise ValueError("Source object changed while the mirror was reading it.")
        count = 0
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            count += len(chunk)
            if count > size:
                raise ValueError("Source returned more bytes than reported.")
            digest.update(chunk)
            file.write(chunk)
        if count != size:
            raise ValueError("Source object download was incomplete.")
        file.seek(0)
        checksum = base64.b64encode(digest.digest()).decode("ascii")
        headers = {
            field: remote[field]
            for field in (
                "ContentType",
                "CacheControl",
                "ContentDisposition",
                "ContentEncoding",
                "ContentLanguage",
            )
            if field in remote
        }
        saved = destination.put_object(
            Bucket=bucket,
            Key=destination_key,
            Body=file,
            ContentLength=size,
            ChecksumSHA256=checksum,
            Metadata={"source-fingerprint": fingerprint},
            **headers,
        )
    version = saved.get("VersionId")
    if version in (None, "null") or saved.get("ChecksumSHA256") != checksum:
        raise ValueError(
            "AWS did not confirm the expected checksum and object version."
        )
    return record(version, checksum, size), True


def record(version, checksum, size):
    return {"version_id": version, "sha256": checksum, "bytes": size}


def validate_source_bucket(params, **kwargs):
    # Supabase's legacy production student bucket contains spaces.
    validated = dict(params)
    if validated.get("Bucket") == "Amaris Mathematics Academy":
        validated["Bucket"] = "Amaris-Mathematics-Academy"
    validate_bucket_name(validated, **kwargs)


def source_client(project, region, credentials):
    session = boto3.Session()
    session.events.unregister("before-parameter-build.s3", validate_bucket_name)
    session.events.register("before-parameter-build.s3", validate_source_bucket)
    return session.client(
        "s3",
        endpoint_url=f"https://{project}.storage.supabase.co/storage/v1/s3",
        region_name=region,
        aws_access_key_id=credentials["access_key"],
        aws_secret_access_key=credentials["secret_key"],
        config=Config(
            connect_timeout=5,
            read_timeout=30,
            retries={"total_max_attempts": 3},
            signature_version="s3v4",
            s3={"addressing_style": "path"},
        ),
    )


def sync(source, destination, bucket, project, source_buckets):
    lease = acquire_lease(destination, bucket)
    if lease is None:
        return {"status": "busy"}
    try:
        counts = {folder: 0 for folder in FOLDERS}
        copied = 0
        manifest = {"source_project": project, "buckets": source_buckets, "folders": {}}
        for folder in FOLDERS:
            if not head(destination, bucket, f"{folder}/"):
                destination.put_object(
                    Bucket=bucket, Key=f"{folder}/", Body=b"", IfNoneMatch="*"
                )
            source_bucket = source_buckets[folder]
            paginator = source.get_paginator("list_objects_v2")
            folder_items = {}
            for page in paginator.paginate(Bucket=source_bucket):
                for item in page.get("Contents", []):
                    entry, uploaded = copy_object(
                        source, source_bucket, destination, bucket, folder, item
                    )
                    folder_items[item["Key"]] = entry
                    copied += int(uploaded)
            counts[folder] = len(folder_items)
            manifest["folders"][folder] = folder_items
        body = encoded(manifest)
        checksum = sha256_b64(body)
        if head(destination, bucket, MANIFEST).get("ChecksumSHA256") != checksum:
            saved = destination.put_object(
                Bucket=bucket,
                Key=MANIFEST,
                Body=body,
                ContentType="application/json",
                ChecksumSHA256=checksum,
            )
            if (
                saved.get("VersionId") in (None, "null")
                or saved.get("ChecksumSHA256") != checksum
            ):
                raise ValueError(
                    "AWS did not confirm a new version of the restore manifest."
                )
        return {"status": "ok", "counts": counts, "copied": copied}
    finally:
        destination.put_object(
            Bucket=bucket,
            Key=LEASE,
            Body=b"0",
            Metadata={"expires-at": "0"},
            IfMatch=lease,
        )


def lambda_handler(event, context):
    try:
        project = os.environ["SOURCE_PROJECT"]
        config = Config(
            connect_timeout=5, read_timeout=30, retries={"total_max_attempts": 3}
        )
        secret = boto3.client("ssm", config=config).get_parameter(
            Name=os.environ["SOURCE_PARAMETER"], WithDecryption=True
        )["Parameter"]["Value"]
        credentials = json.loads(secret)
        source = source_client(project, os.environ["SOURCE_REGION"], credentials)
        source_buckets = dict(
            zip(FOLDERS, json.loads(os.environ["SOURCE_BUCKETS"]), strict=True)
        )
        result = sync(
            source,
            boto3.client("s3", config=config),
            os.environ["DESTINATION_BUCKET"],
            project,
            source_buckets,
        )
        print(json.dumps(result))
        return result
    except Exception as exc:  # noqa: BLE001 - redact provider URLs and object keys
        # AWS and Supabase exceptions can embed object keys and URLs.
        provider_code = (
            exc.response.get("Error", {}).get("Code")
            if isinstance(exc, ClientError)
            else None
        )
        if provider_code and len(provider_code) < 64 and provider_code.isalnum():
            raise RuntimeError(
                f"Storage mirror failed ({type(exc).__name__}, {provider_code})."
            ) from None
        raise RuntimeError(f"Storage mirror failed ({type(exc).__name__}).") from None
