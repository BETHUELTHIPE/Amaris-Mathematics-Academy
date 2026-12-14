"""Synthetic only. Uses the existing archive stack, no SNS triggers or external email."""
import base64
import csv
import hashlib
import io
import os
import smtplib
import sys
import uuid
from email.message import EmailMessage
from pathlib import Path

import boto3

from acceptance import ACCOUNT, ARCHIVE, REGION, SOURCE, STACK, call
from archive import archive, content, letterhead_html, letterhead_text

sys.path.insert(0, str(Path.cwd() / "backend"))
from school_portal.smtp_test_fixture import TestMailbox
from school_portal.tutor_csv import TUTOR_CSV_HEADERS, write_row


def main():
    assert os.environ["AWS_REGION"] == REGION
    assert call("sts", "get-caller-identity")["Account"] == ACCOUNT
    (stack,) = call("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"]
    assert stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
    assert {"Environment": "staging", "Scope": "synthetic-csv-only"}.items() <= {
        row["Key"]: row["Value"] for row in stack["Tags"]
    }.items()
    outputs = {row["OutputKey"]: row["OutputValue"] for row in stack["Outputs"]}
    assert outputs["PrivateArchiveBucket"] == ARCHIVE and outputs["StagingCSVInputBucket"] == SOURCE
    original = io.BytesIO()
    write_row(original, TUTOR_CSV_HEADERS)
    write_row(original, ("Test", "Tutor", "", "tutor@example.test", "1001", 1,
                         "login", "", "2026-12-11T08:30:00+02:00", 40, None, ""))
    physical = original.getvalue()
    head, row = list(csv.reader(io.StringIO(physical.decode("utf-8"))))
    assert head[:4] == ["NAME", "SURNAME", "CELL", "EMAIL"] and len(head) == len(row)
    assert row[:4] == ["Test", "Tutor", "", "tutor@example.test"]
    checksum = base64.b64encode(hashlib.sha256(physical).digest()).decode("ascii")
    # This path DOES NOT match either of the live S3 notification rules.
    ref = "attachment-canary/" + uuid.uuid4().hex
    name = "tutors_activity.csv"
    key = ref + "/" + name
    s3 = boto3.client("s3", region_name=REGION)
    put = s3.put_object(Bucket=SOURCE, Key=key, Body=physical, ContentType="text/csv",
                        ChecksumSHA256=checksum, ServerSideEncryption="AES256",
                        ExpectedBucketOwner=ACCOUNT, IfNoneMatch="*")
    version = put["VersionId"]
    assert version not in ("", "null")
    cfg = {"SOURCE": SOURCE, "ARCHIVE": ARCHIVE, "ACCOUNT": ACCOUNT}
    archive(s3, cfg, ref, content(s3, cfg, key, version))
    copy = s3.get_object(Bucket=ARCHIVE, Key=f"csv-backups/{ref}.csv",
                         ExpectedBucketOwner=ACCOUNT, ChecksumMode="ENABLED")
    with copy["Body"] as source:
        data = source.read(len(physical) + 1)
    assert data == physical and copy["ChecksumSHA256"] == checksum
    assert copy["ServerSideEncryption"] == "AES256"

    sender, receiver = "reports@example.test", "admin@example.test"
    subject = "[STAGING] Tutor CSV standard fields"
    body = "One synthetic tutor activity report is attached."
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, receiver, subject
    msg.set_content(letterhead_text(body))
    msg.add_alternative(letterhead_html(subject, body), subtype="html")
    msg.add_attachment(data, maintype="text", subtype="csv", filename=name)
    inbox = TestMailbox()
    try:
        with smtplib.SMTP("127.0.0.1", inbox.port, timeout=6) as smtp:
            smtp.send_message(msg)
        ((dest, received),) = inbox.messages(subject)
        assert dest == (receiver,)
        payload = received.get_body(preferencelist=("html",)).get_content()
        assert "Amaris Mathematics Academy logo" in payload and "27 Tshivhase Street" in payload
        (attached,) = list(received.iter_attachments())
        assert attached.get_filename() == name and attached.get_payload(decode=True) == physical
    finally:
        inbox.close()
    print("TUTOR_CSV_FIELDS_PRIVATE_S3_AND_BRANDED_LOOPBACK_ATTACHMENT_PASS", flush=True)


if __name__ == "__main__":
    main()
