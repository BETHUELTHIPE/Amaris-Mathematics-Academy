"""Private S3 source -> encrypted archive -> MIME SMTP attachment readback.

This does not connect the live SNS topic to file attachments or send outside loopback.
The input prefix deliberately does not match the currently enabled SNS S3 trigger.
"""
import base64
import hashlib
import os
import smtplib
import sys
import uuid
from pathlib import Path

import boto3

from acceptance import ACCOUNT, ARCHIVE, REGION, SOURCE, STACK, call
from archive import archive, content
from attachment_fixture_source import tutor_fixture_bytes
from attachment_notice import FILENAME, SHA256, SUBJECT, compose_verified_fixture

sys.path.insert(0, str(Path.cwd() / "backend"))
from school_portal.smtp_test_fixture import TestMailbox


def main():
    assert os.environ.get("AWS_REGION") == REGION
    assert call("sts", "get-caller-identity")["Account"] == ACCOUNT
    (stack,) = call("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"]
    assert stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
    assert {("Environment", "staging"), ("Scope", "synthetic-csv-only")} <= {
        (tag["Key"], tag["Value"]) for tag in stack["Tags"]
    }
    outs = {v["OutputKey"]: v["OutputValue"] for v in stack["Outputs"]}
    assert outs["StagingCSVInputBucket"] == SOURCE and outs["PrivateArchiveBucket"] == ARCHIVE
    fixture = tutor_fixture_bytes()
    assert hashlib.sha256(fixture).hexdigest() == SHA256
    csv_sha = base64.b64encode(hashlib.sha256(fixture).digest()).decode("ascii")
    ref = "attachment-canary/" + uuid.uuid4().hex
    key = ref + "/" + FILENAME
    client = boto3.client("s3", region_name=REGION)
    metadata = client.put_object(
        Bucket=SOURCE, Key=key, Body=fixture, ContentType="text/csv", ChecksumSHA256=csv_sha,
        ServerSideEncryption="AES256", ExpectedBucketOwner=ACCOUNT, IfNoneMatch="*",
    )
    expected_version = metadata["VersionId"]
    assert expected_version not in ("", "null")
    cfg = {"SOURCE": SOURCE, "ARCHIVE": ARCHIVE, "ACCOUNT": ACCOUNT}
    archive(client, cfg, ref, content(client, cfg, key, expected_version))
    backup = client.get_object(Bucket=ARCHIVE, Key=f"csv-backups/{ref}.csv", ExpectedBucketOwner=ACCOUNT,
                               ChecksumMode="ENABLED")
    with backup["Body"] as f:
        archived = f.read()
    assert backup["ServerSideEncryption"] == "AES256"
    assert backup["ChecksumSHA256"] == csv_sha and archived == fixture
    print("TUTOR_CSV_PRIVATE_S3_EXACT_BYTES_VERIFIED", flush=True)

    sender, to = "amaris-staging@example.test", "superuser-fixture@example.test"
    mail = compose_verified_fixture(archived, sender, to)
    with_test = TestMailbox()
    try:
        with smtplib.SMTP("127.0.0.1", with_test.port, timeout=6) as smtp:
            smtp.send_message(mail)
        ((recipients, received),) = with_test.messages(SUBJECT)
        assert recipients == (to,)
        (attachment,) = list(received.iter_attachments())
        assert attachment.get_filename() == FILENAME
        assert attachment.get_content_type() == "text/csv"
        assert hashlib.sha256(attachment.get_payload(decode=True)).hexdigest() == SHA256
        assert attachment.get_payload(decode=True) == archived
    finally:
        with_test.close()
    print("TUTOR_CSV_SMTP_ATTACHMENT_MATCHED_ARCHIVE_SHA256", flush=True)


if __name__ == "__main__":
    main()
