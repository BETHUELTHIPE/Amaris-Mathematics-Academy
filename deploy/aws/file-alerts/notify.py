"""Summarize storage activity without sending private object keys by email."""

import hashlib
import json
import os
from datetime import datetime
from urllib.parse import unquote_plus

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

FOLDERS = {"students": "Students", "tutors": "Tutors", "django-admin": "Django Admin"}
KINDS = {
    "ObjectCreated": "File uploaded or replaced",
    "ObjectRemoved": "File deleted",
    "ObjectTagging:Put": "File tags set",
    "ObjectTagging:Delete": "File tags removed",
    "ObjectAnnotation:Put": "File annotation set",
    "ObjectAnnotation:Delete": "File annotation removed",
    "ObjectAcl:Put": "File access controls updated",
    "ObjectRetention:Put": "File retention updated",
    "ObjectRestore:Post": "File restore requested",
    "ObjectRestore:Completed": "File restore completed",
    "ObjectRestore:Delete": "Temporary restore expired",
    "LifecycleExpiration": "File expired",
    "LifecycleTransition": "File storage class changed",
    "IntelligentTiering": "File access tier changed",
    "Replication": "File replication event",
    "ReducedRedundancyLostObject": "File lost in reduced redundancy storage",
}


def digest(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def summarize(record, buckets, region):
    s3 = record["s3"]
    bucket = s3["bucket"]["name"]
    event = record["eventName"]
    operation = KINDS.get(event) or KINDS.get(event.partition(":")[0])
    if (
        record["eventSource"] != "aws:s3"
        or record["awsRegion"] != region
        or bucket not in buckets
        or s3["bucket"]["arn"] != f"arn:aws:s3:::{bucket}"
        or not operation
    ):
        raise ValueError("Unexpected object event")
    obj = s3["object"]
    key = unquote_plus(obj["key"])
    folder, _, name = key.partition("/")
    if not name or folder not in FOLDERS:
        return None
    occurred = datetime.fromisoformat(record["eventTime"]).isoformat(timespec="seconds")
    request_id = (record.get("responseElements") or {}).get("x-amz-request-id")
    return {
        "id": digest(
            bucket,
            key,
            event,
            occurred,
            request_id,
            obj.get("sequencer"),
            obj.get("versionId"),
        ),
        "file": digest(bucket, key),
        "environment": buckets[bucket],
        "folder": FOLDERS[folder],
        "operation": operation,
        "time": occurred,
    }


def process(event, publish, buckets, region):
    failed = []
    accepted = []
    rows = {}
    for message in event["Records"]:
        receipt = {"itemIdentifier": message["messageId"]}
        try:
            payload = json.loads(message["body"])
            if (
                payload.get("Event") == "s3:TestEvent"
                and payload.get("Bucket") in buckets
            ):
                continue
            parsed = [
                summarize(record, buckets, region) for record in payload["Records"]
            ]
        except (KeyError, TypeError, ValueError, AttributeError):
            print(
                json.dumps(
                    {"status": "invalid_event", "queue_message": message["messageId"]}
                )
            )
            failed.append(receipt)
            continue
        for row in parsed:
            if row is not None:
                rows[row["id"]] = row
        accepted.append(receipt)
    if not rows:
        return {"batchItemFailures": failed}

    lines = [
        f"{row['time']} | {row['environment']} | {row['folder']} | {row['operation']} | Ref {row['file'][:12]}"
        for row in rows.values()
    ]
    text = "\n".join([
        "Amaris Mathematics Academy",
        "MATHEMATICS · LEARNING · PROGRESS",
        "Managing Director: Bethuel Moukangwe",
        "Cell: 071 415 6665 | Email: bethuelmoukangwe8@gmail.com",
        "Address: 27 Tshivhase Street, Atteridgeville, Pretoria, Gauteng, 0008",
        "Web: https://amaris-mathematics-academy.bethuelthipe.chatgpt.site",
        "",
        "AWS S3 file activity",
        "",
        *lines,
        "",
        "Amaris Mathematics Academy | Professional mathematics education and learner support",
    ])
    try:
        result = publish(
            Subject=f"Amaris S3 files - {len(rows)} event(s)", Message=text
        )
    except (ClientError, BotoCoreError):
        print(json.dumps({"status": "sns_publish_failed", "events": len(rows)}))
        return {"batchItemFailures": failed + accepted}
    for row in rows.values():
        print(
            json.dumps(
                {"status": "sns_accepted", "sns_message_id": result["MessageId"], **row}
            )
        )
    return {"batchItemFailures": failed}


def handler(event, context):
    sns = boto3.client(
        "sns",
        config=Config(
            connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2}
        ),
    )
    buckets = {
        os.environ["STAGING_BUCKET"]: "Staging",
        os.environ["PRODUCTION_BUCKET"]: "Production",
    }
    return process(
        event,
        lambda **message: sns.publish(TopicArn=os.environ["TOPIC_ARN"], **message),
        buckets,
        os.environ["AWS_REGION"],
    )
