"""Publish one approved synthetic CSV success notice only after the subscriber confirms."""
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from acceptance import ACCOUNT, ARCHIVE, REGION, SOURCE, STACK, call, wait_until_notice
from subscribe import recipient

KEY = "csv-canary/approved-admin-test-20261214.csv"


def run():
    assert os.environ.get("AWS_REGION") == REGION
    assert call("sts", "get-caller-identity")["Account"] == ACCOUNT
    (stack,) = call("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"]
    assert stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
    assert {"Environment": "staging", "Scope": "synthetic-csv-only"}.items() <= {
        field["Key"]: field["Value"] for field in stack["Tags"]
    }.items()
    outputs = {x["OutputKey"]: x["OutputValue"] for x in stack["Outputs"]}
    assert outputs["StagingCSVInputBucket"] == SOURCE and outputs["PrivateArchiveBucket"] == ARCHIVE
    topic, queue = outputs["NotificationTopic"], outputs["SyntheticInboxURL"]
    assert topic.startswith(f"arn:aws:sns:{REGION}:{ACCOUNT}:")
    assert queue.startswith(f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/")
    email = recipient()
    end = time.monotonic() + 420
    while time.monotonic() < end:
        subscriptions = call("sns", "list-subscriptions-by-topic", "--topic-arn", topic)["Subscriptions"]
        assert all(row["Protocol"] == "sqs" or (
            row["Protocol"] == "email" and row["Endpoint"].casefold() == email
        ) for row in subscriptions)
        matches = [row for row in subscriptions if row["Protocol"] == "email"]
        assert len(matches) <= 1
        if matches and matches[0]["SubscriptionArn"].startswith(f"arn:aws:sns:{REGION}:{ACCOUNT}:"):
            break
        time.sleep(12)
    else:
        print("CSV_ADMIN_TEST_NOT_SENT_CONTACT_UNCONFIRMED", flush=True)
        return
    try:
        call("s3api", "head-object", "--bucket", SOURCE, "--key", KEY, "--expected-bucket-owner", ACCOUNT)
    except RuntimeError as exc:
        assert str(exc).endswith(("404", "NoSuchKey")), str(exc)
    else:
        print("CSV_ADMIN_TEST_ALREADY_TRIGGERED_NO_DUPLICATE_UPLOAD", flush=True)
        return
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "fixture.csv"
        data = b"check\nsynthetic\n"
        path.write_bytes(data)
        created = call("s3api", "put-object", "--bucket", SOURCE, "--key", KEY, "--if-none-match", "*",
                       "--expected-bucket-owner", ACCOUNT, "--content-type", "text/csv", "--body", str(path))
        version = created.get("VersionId")
        assert version not in (None, "null", "")
        ref = hashlib.sha256(json.dumps([SOURCE, KEY, version]).encode()).hexdigest()
        wait_until_notice(
            queue, topic, ref, "[STAGING] Amaris CSV backup: backed up",
            "the encrypted copy passed checksum verification",
        )
        print("CSV_ADMIN_TEST_PUBLISHED_AFTER_CONFIRMED_SUBSCRIPTION", flush=True)
        print(f"CSV_ADMIN_TEST_REFERENCE={ref}", flush=True)


if __name__ == "__main__":
    run()
