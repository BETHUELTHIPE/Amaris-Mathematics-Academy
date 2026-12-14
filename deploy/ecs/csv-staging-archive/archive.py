"""Versioned S3 CSV archive and privacy-safe SNS notices (Stockholm fixture only)."""
import base64
import hashlib
import json
import os
import re
from urllib.parse import unquote_plus

# CloudFormation prepends the shared, dependency-free layout to index.py.
# The same module is imported from source for repository tests and tools.
if "letterhead_html" not in globals():
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    layout_file = Path(__file__).resolve().parents[3] / "backend" / "amaris_cms" / "letterhead_layout.py"
    layout_spec = spec_from_file_location("amaris_letterhead_layout", layout_file)
    _layout = module_from_spec(layout_spec)
    layout_spec.loader.exec_module(_layout)
    letterhead_html, letterhead_text = _layout.letterhead_html, _layout.letterhead_text

SES_PREFIX = "csv-ses-canary/"
SES_FIXTURE_SHA = "ad561813dab3af3c88518bade94d335ca78c215b2f9abf2790a5d2f56af376c1"
SES_ADMIN = "bethuelmoukangwe8@gmail.com"
SES_SIMULATOR = "success@simulator.amazonses.com"
SES_FILENAME = "Tutor_Activities_Stockholm_Staging.csv"
SES_SUBJECT = "[STAGING SES] Tutor activities CSV backed up to S3"
SES_BODY = (
    "The tutor activities CSV was saved to private AWS S3 in Stockholm. "
    "The attached CSV is an exact copy and contains seven synthetic activity records. "
    "No live tutor data is included."
)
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
    "not_synthetic_fixture": "The upload did not match the approved synthetic CSV.",
    "checksum_mismatch": "The private backup could not be verified against the original.",
}


class BackupError(RuntimeError):
    pass


def notify(sns, cfg, outcome, ref, reason):
    subject = f"[STAGING] Amaris CSV backup: {outcome}"
    message = f"Status: {outcome}\nReference: {ref}\n{reason}\nNo learner data is included."
    sns.publish(TopicArn=cfg["TOPIC"], Subject=subject, Message=letterhead_text(message))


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
    is_standard = re.fullmatch(r"csv-canary/[A-Za-z0-9/_-]{1,950}\.csv", key)
    is_ses = cfg.get("SES_RECIPIENT") and key == cfg.get("SES_CANARY_KEY") and re.fullmatch(r"csv-ses-canary/[a-f0-9]{32}\.csv", key)
    if (
        bucket != cfg["SOURCE"] or bucket == cfg["ARCHIVE"]
        or not (is_standard or is_ses)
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


def ses_attachment(s3, ses, cfg, ref, raw):
    recipient = cfg["SES_RECIPIENT"]
    if recipient not in {SES_ADMIN, SES_SIMULATOR} or ses is None:
        raise BackupError("SES destination is not approved")
    if hashlib.sha256(raw).hexdigest() != SES_FIXTURE_SHA:
        raise BackupError("Only the approved synthetic tutor CSV can be attached")
    args = {"Bucket": cfg["ARCHIVE"], "ExpectedBucketOwner": cfg["ACCOUNT"]}
    try:
        saved = s3.get_object(**args, Key=f"csv-backups/{ref}.csv", ChecksumMode="ENABLED")
        with saved["Body"] as body:
            archived = body.read(len(raw) + 1)
        if archived != raw or saved.get("ServerSideEncryption") != "AES256":
            raise BackupError("Archived attachment differs from the approved fixture")
        # Claim before SES. SendEmail has no idempotency token; never automatically
        # resend after an ambiguous response. A failed attempt requires reconciliation.
        s3.put_object(**args, Key=f"ses-claims/{ref}", Body=b"attempted",
                      ServerSideEncryption="AES256", IfNoneMatch="*")
    except BackupError:
        raise
    except Exception as exc:
        if str(getattr(exc, "response", {}).get("Error", {}).get("Code")) in {"412", "PreconditionFailed"}:
            return False
        raise BackupError("Could not verify or claim the SES attachment") from None
    try:
        result = ses.send_email(
            FromEmailAddress=SES_ADMIN,
            Destination={"ToAddresses": [recipient]},
            Content={"Simple": {
                "Subject": {"Data": SES_SUBJECT, "Charset": "UTF-8"},
                "Body": {
                    "Text": {"Data": letterhead_text(SES_BODY), "Charset": "UTF-8"},
                    "Html": {"Data": letterhead_html("Tutor activities CSV backed up to S3", SES_BODY),
                             "Charset": "UTF-8"},
                },
                "Attachments": [{"FileName": SES_FILENAME, "RawContent": archived,
                                 "ContentType": "text/csv", "ContentDisposition": "ATTACHMENT",
                                 "ContentTransferEncoding": "BASE64"}],
            }},
        )
        if not result.get("MessageId"):
            raise ValueError("SES acceptance not confirmed")
    except Exception:
        raise BackupError("SES acceptance not confirmed; reconcile before resending") from None
    print(f"STAGING_SES_ATTACHMENT_ACCEPTED reference={ref}")
    return True


def process(event, s3, sns, cfg, ses=None):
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
            if key.startswith(SES_PREFIX) and hashlib.sha256(raw).hexdigest() != SES_FIXTURE_SHA:
                raise BackupError("not_synthetic_fixture")
            archive(s3, cfg, ref, raw)
        except BackupError as exc:
            reason = str(exc)
            notify(sns, cfg, "backup failed", ref, ARCHIVE_REASONS[reason])
            retry = retry or reason not in {"file_too_large", "not_synthetic_fixture"}
        else:
            if key.startswith(SES_PREFIX):
                try:
                    ses_attachment(s3, ses, cfg, ref, raw)
                except BackupError as exc:
                    notify(sns, cfg, "attachment failed", ref, str(exc))
                    raise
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
    cfg["SES_RECIPIENT"] = os.environ.get("SES_RECIPIENT", "")
    cfg["SES_CANARY_KEY"] = os.environ.get("SES_CANARY_KEY", "")
    if cfg["SES_RECIPIENT"]:
        from botocore.config import Config
        ses = boto3.client("sesv2", config=Config(retries={"total_max_attempts": 1}))
    else:
        ses = None
    return process(event, boto3.client("s3"), boto3.client("sns"), cfg, ses)
