"""Versioned S3 CSV archive and privacy-safe SNS notices (Stockholm fixture only)."""
import base64
import hashlib
import json
import os
import re
from urllib.parse import unquote_plus

MAX_BYTES = 32 * 1024 * 1024
UPLOAD_REASONS = {
    "storage_unavailable": "The application could not save the CSV to S3.",
    "conversion_storage_failed": "The application could not save the converted CSV to S3.",
    "upload_rejected": "The application rejected the CSV before upload.",
}
ARCHIVE_REASONS = {
    "source_unavailable": "S3 did not return the original object version.",
    "file_too_large": "The object exceeded this staging workflow’s 32 MiB test limit.",
    "archive_unavailable": "S3 did not confirm the private backup copy.",
    "checksum_mismatch": "The private backup could not be verified against the original.",
}


class BackupError(RuntimeError):
    pass


def notify(sns, cfg, outcome, ref, reason):
    subject = f"[STAGING] Amaris CSV backup: {outcome}"
    message = f"Status: {outcome}\nReference: {ref}\n{reason}\nNo learner data is included."
    sns.publish(TopicArn=cfg["TOPIC"], Subject=subject, Message=message)


def checked_record(record, cfg):
    if record.get("eventSource") != "aws:s3" or not record.get("eventName", "").startswith("ObjectCreated:"):
        return None
    if record.get("awsRegion") != "eu-north-1":
        return None
    try:
        bucket = record["s3"]["bucket"]["name"]
        obj = record["s3"]["object"]
        key = unquote_plus(obj["key"], errors="strict")
        version = obj["versionId"]
    except (KeyError, TypeError, UnicodeError, AttributeError):
        return None
    if (
        bucket != cfg["SOURCE"] or bucket == cfg["ARCHIVE"]
        or not key.startswith("csv-canary/") or not key.endswith(".csv")
        or not re.fullmatch(r"csv-canary/[A-Za-z0-9/_-]{1,950}\.csv", key)
        or not isinstance(version, str) or version in {"", "null"} or len(version) > 1024
    ):
        return None
    return key, version


def content(s3, cfg, key, version):
    try:
        obj = s3.get_object(Bucket=cfg["SOURCE"], Key=key, VersionId=version, ExpectedBucketOwner=cfg["ACCOUNT"])
        body = obj["Body"]
    except Exception:
        raise BackupError("source_unavailable") from None
    try:
        if obj["ContentLength"] > MAX_BYTES:
            raise BackupError("file_too_large")
        raw = body.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise BackupError("file_too_large")
        if len(raw) != obj["ContentLength"] or obj.get("VersionId") != version:
            raise BackupError("source_unavailable")
        return raw
    except BackupError:
        raise
    except Exception:
        raise BackupError("source_unavailable") from None
    finally:
        body.close()


def archive(s3, cfg, ref, raw):
    key = f"csv-backups/{ref}.csv"
    checksum = base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii")
    args = {"Bucket": cfg["ARCHIVE"], "Key": key, "ExpectedBucketOwner": cfg["ACCOUNT"]}
    try:
        s3.put_object(**args, Body=raw, ContentType="text/csv", ChecksumSHA256=checksum,
                      ServerSideEncryption="AES256", IfNoneMatch="*")
    except Exception as exc:
        response = getattr(exc, "response", {})
        if str(response.get("Error", {}).get("Code")) not in {"412", "PreconditionFailed"}:
            raise BackupError("archive_unavailable") from None
    try:
        saved = s3.head_object(**args, ChecksumMode="ENABLED")
    except Exception:
        raise BackupError("archive_unavailable") from None
    if (
        saved.get("ChecksumSHA256") != checksum or saved.get("ServerSideEncryption") != "AES256"
        or saved.get("ContentLength") != len(raw) or saved.get("VersionId") in {None, "null", ""}
    ):
        raise BackupError("checksum_mismatch")


def process(event, s3, sns, cfg):
    if event.get("kind") == "django-csv-upload-failed":
        # Only an explicitly authorised AWS IAM caller can invoke this branch.
        ref, reason = event.get("reference"), event.get("reason")
        if (
            not isinstance(ref, str) or not re.fullmatch(r"[a-f0-9]{32}", ref)
            or not isinstance(reason, str) or reason not in UPLOAD_REASONS
        ):
            raise ValueError("Invalid upload failure notice")
        notify(sns, cfg, "upload failed", ref, UPLOAD_REASONS[reason])
        return {"failures": 1}

    backed_up = 0
    retry = False
    for record in event.get("Records", []):
        checked = checked_record(record, cfg)
        if checked is None:
            continue
        key, version = checked
        ref = hashlib.sha256(json.dumps([cfg["SOURCE"], key, version]).encode()).hexdigest()
        try:
            raw = content(s3, cfg, key, version)
            archive(s3, cfg, ref, raw)
        except BackupError as exc:
            reason = str(exc)
            notify(sns, cfg, "backup failed", ref, ARCHIVE_REASONS[reason])
            retry = retry or reason != "file_too_large"
        else:
            notify(sns, cfg, "backed up", ref, "S3 accepted the upload and the encrypted copy passed checksum verification.")
            backed_up += 1
    if retry:
        raise BackupError("One or more CSV objects must be retried")
    return {"backed_up": backed_up}


def handler(event, _context):
    if os.environ.get("AWS_REGION") != "eu-north-1":
        raise ValueError("Stockholm staging only")
    cfg = {name: os.environ[name] for name in ("ACCOUNT", "SOURCE", "ARCHIVE", "TOPIC")}
    if cfg["ACCOUNT"] != "110156539003":
        raise ValueError("Unexpected AWS account")
    import boto3
    return process(event, boto3.client("s3"), boto3.client("sns"), cfg)
