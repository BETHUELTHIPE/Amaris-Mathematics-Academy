"""Validate private buckets, preserve existing notifications and test SNS delivery."""

import argparse
import json
import time
from collections import Counter
from urllib.parse import unquote
from uuid import uuid4

import boto3
from notify import FOLDERS, digest

ACCOUNT = "110156539003"
REGION = "eu-north-1"
STACK = "amaris-file-storage-alerts"
TOPIC = f"arn:aws:sns:{REGION}:{ACCOUNT}:amaris-staging-cloudwatch-alarms"
OPERATOR = "bethuelmoukangwe30@gmail.com"
BUCKETS = {
    f"amaris-{name.lower()}-storage-mirror-{ACCOUNT}-{REGION}": name
    for name in ("Staging", "Production")
}
NOTIFICATION_PREFIX = "amaris-file-alerts-"
EVENTS = [
    "s3:ObjectCreated:*",
    "s3:ObjectRemoved:*",
    "s3:ObjectTagging:*",
    "s3:ObjectAnnotation:*",
    "s3:ObjectAcl:Put",
    "s3:ObjectRetention:Put",
    "s3:ObjectRestore:*",
    "s3:LifecycleExpiration:*",
    "s3:LifecycleTransition",
    "s3:IntelligentTiering",
    "s3:Replication:*",
    "s3:ReducedRedundancyLostObject",
]


def outputs(session, stack):
    item = session.client("cloudformation").describe_stacks(StackName=stack)["Stacks"][
        0
    ]
    if item["StackStatus"] not in {
        "CREATE_COMPLETE",
        "UPDATE_COMPLETE",
        "UPDATE_ROLLBACK_COMPLETE",
    }:
        raise RuntimeError("The selected CloudFormation stack is not stable.")
    return {entry["OutputKey"]: entry["OutputValue"] for entry in item["Outputs"]}


def preflight(session):
    if session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("AWS account does not match the Academy buckets.")
    s3 = session.client("s3")
    for bucket, environment in BUCKETS.items():
        if (
            outputs(session, f"amaris-{environment.lower()}-storage-mirror")["Bucket"]
            != bucket
        ):
            raise RuntimeError(
                "The monitored bucket is not the verified mirror bucket."
            )
        kwargs = {"Bucket": bucket, "ExpectedBucketOwner": ACCOUNT}
        block = s3.get_public_access_block(**kwargs)["PublicAccessBlockConfiguration"]
        if len(block) != 4 or not all(block.values()):
            raise RuntimeError("The file storage bucket must block all public access.")
        if s3.get_bucket_versioning(**kwargs).get("Status") != "Enabled":
            raise RuntimeError("The file storage bucket must be versioned.")
    sns = session.client("sns")
    subscriptions = [
        row
        for page in sns.get_paginator("list_subscriptions_by_topic").paginate(
            TopicArn=TOPIC
        )
        for row in page["Subscriptions"]
    ]
    subscribed = [row for row in subscriptions if row["SubscriptionArn"] != "Deleted"]
    if len(subscribed) != 1:
        raise RuntimeError("Expected exactly the existing operator email subscription.")
    row = subscribed[0]
    if (
        row["Protocol"] != "email"
        or row["Endpoint"].lower() != OPERATOR
        or not row["SubscriptionArn"].startswith(TOPIC + ":")
    ):
        raise RuntimeError("The operator email subscription is missing or unconfirmed.")
    attributes = sns.get_subscription_attributes(
        SubscriptionArn=row["SubscriptionArn"]
    )["Attributes"]
    if json.loads(attributes.get("FilterPolicy", "{}")):
        raise RuntimeError(
            "The existing SNS email subscription contains a message filter."
        )
    print(
        "Verified both private AWS buckets and the confirmed Academy SNS email subscription.",
        flush=True,
    )


def notification_configuration(s3, bucket):
    config = s3.get_bucket_notification_configuration(
        Bucket=bucket, ExpectedBucketOwner=ACCOUNT
    )
    config.pop("ResponseMetadata", None)
    return config


def desired_configuration(existing, queue):
    rules = [
        row
        for row in existing.get("QueueConfigurations", [])
        if row.get("Id") not in {NOTIFICATION_PREFIX + folder for folder in FOLDERS}
    ]
    for folder in FOLDERS:
        rules.append(
            {
                "Id": NOTIFICATION_PREFIX + folder,
                "QueueArn": queue,
                "Events": EVENTS,
                "Filter": {
                    "Key": {"FilterRules": [{"Name": "prefix", "Value": f"{folder}/"}]}
                },
            }
        )
    return {**existing, "QueueConfigurations": rules}


def normalized(config):
    result = {}
    for key, value in config.items():
        if key.endswith("Configurations"):
            if value:
                rows = []
                for row in value:
                    item = {**row, "Events": sorted(row["Events"])}
                    if rules := row.get("Filter", {}).get("Key", {}).get("FilterRules"):
                        item["Filter"] = {
                            "Key": {
                                "FilterRules": sorted(
                                    (
                                        {
                                            "Name": rule["Name"].lower(),
                                            "Value": unquote(rule["Value"]),
                                        }
                                        for rule in rules
                                    ),
                                    key=lambda rule: (rule["Name"], rule["Value"]),
                                )
                            }
                        }
                    rows.append(item)
                result[key] = sorted(rows, key=lambda row: row.get("Id", ""))
        else:
            result[key] = value
    return result


def enable(session):
    queue = outputs(session, STACK)["QueueArn"]
    if not queue.startswith(f"arn:aws:sqs:{REGION}:{ACCOUNT}:{STACK}-PendingEvents-"):
        raise RuntimeError("Unexpected object event queue ARN.")
    s3 = session.client("s3")
    for bucket, environment in BUCKETS.items():
        original = notification_configuration(s3, bucket)
        target = desired_configuration(original, queue)
        if normalized(target) != normalized(original):
            s3.put_bucket_notification_configuration(
                Bucket=bucket,
                ExpectedBucketOwner=ACCOUNT,
                NotificationConfiguration=target,
            )
        expected = normalized(target)
        for attempt in range(8):
            saved = normalized(notification_configuration(s3, bucket))
            if saved == expected:
                break
            if attempt < 7:
                time.sleep(4)
        else:
            expected_rules = {
                row["Id"]: row
                for row in expected.get("QueueConfigurations", [])
                if row["Id"].startswith(NOTIFICATION_PREFIX)
            }
            saved_rules = {
                row["Id"]: row
                for row in saved.get("QueueConfigurations", [])
                if row["Id"].startswith(NOTIFICATION_PREFIX)
            }
            for identity, row in expected_rules.items():
                actual = saved_rules.get(identity, {})
                fields = sorted(
                    field for field in row if row[field] != actual.get(field)
                )
                if fields:
                    print(
                        f"{environment} {identity}: provider differs in {fields}.",
                        flush=True,
                    )
                    if "Events" in fields:
                        print(
                            f"Returned S3 events: {actual.get('Events', [])}",
                            flush=True,
                        )
                    if "Filter" in fields:
                        print(
                            f"Returned folder rule: {actual.get('Filter')}", flush=True
                        )
            raise RuntimeError(
                "The saved S3 notification configuration differs from the expected destinations."
            )
        print(
            f"{environment}: S3 notifications enabled for all three role folders.",
            flush=True,
        )


def write_fixture(s3, bucket, folder, key, expected):
    reference = digest(bucket, key)
    location = {"Bucket": bucket, "Key": key, "ExpectedBucketOwner": ACCOUNT}
    versions = []
    try:
        for number in range(2 if folder == "students" else 1):
            result = s3.put_object(
                **location, Body=f"Amaris disposable alert check {number}".encode()
            )
            versions.append(result["VersionId"])
            expected[reference, "File uploaded or replaced"] += 1
        if folder == "tutors":
            current = {**location, "VersionId": versions[-1]}
            s3.put_object_tagging(
                **current,
                Tagging={"TagSet": [{"Key": "Purpose", "Value": "S3AlertSmoke"}]},
            )
            expected[reference, "File tags set"] += 1
            s3.delete_object_tagging(**current)
            expected[reference, "File tags removed"] += 1
    finally:
        for version in versions:
            s3.delete_object(**location, VersionId=version)
            expected[reference, "File deleted"] += 1


def verify(session):
    resources = outputs(session, STACK)
    s3 = session.client("s3")
    started = int(time.time() * 1000)
    expected = Counter()
    observed = {}
    files = {}
    nonce = uuid4().hex
    for bucket, environment in BUCKETS.items():
        config = notification_configuration(s3, bucket)
        if normalized(config) != normalized(
            desired_configuration(config, resources["QueueArn"])
        ):
            raise RuntimeError("A monitored folder's S3 notification is missing.")
        for folder, label in FOLDERS.items():
            key = f"{folder}/file-alert-smoke/{nonce}.txt"
            files[digest(bucket, key)] = (environment, label)
            write_fixture(s3, bucket, folder, key, expected)
    print(
        "Created, replaced, tagged, and removed disposable fixtures in both AWS buckets.",
        flush=True,
    )
    logs = session.client("logs")
    until = time.monotonic() + 420
    while time.monotonic() < until:
        for page in logs.get_paginator("filter_log_events").paginate(
            logGroupName=resources["FunctionLogs"],
            startTime=started,
            filterPattern='"sns_accepted"',
        ):
            for entry in page["events"]:
                try:
                    row = json.loads(entry["message"])
                except ValueError:
                    continue
                if (
                    row.get("status") == "sns_accepted"
                    and row.get("sns_message_id")
                    and row.get("file") in files
                    and files[row["file"]] == (row["environment"], row["folder"])
                ):
                    observed[row["id"]] = (row["file"], row["operation"])
        counts = Counter(observed.values())
        if counts >= expected:
            for reference, (environment, folder) in files.items():
                total = sum(
                    count for (file, _), count in expected.items() if file == reference
                )
                print(
                    f"{environment} {folder}: SNS accepted all {total} expected events.",
                    flush=True,
                )
            return
        time.sleep(12)
    missing = {
        f"{files[reference][0]} {files[reference][1]} {operation}": count
        for (reference, operation), count in (
            expected - Counter(observed.values())
        ).items()
    }
    raise RuntimeError(f"Missing SNS acceptance for: {missing}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preflight", "enable", "verify"])
    args = parser.parse_args()
    session = boto3.Session(region_name=REGION)
    preflight(session)
    if args.action == "enable":
        enable(session)
    elif args.action == "verify":
        verify(session)


if __name__ == "__main__":
    main()
