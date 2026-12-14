"""Exercise the one approved synthetic stack; never touch existing buckets or external email."""
import base64
import hashlib
import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

REGION = "eu-north-1"
ACCOUNT = "110156539003"
STACK = "amaris-staging-csv-archive-synthetic"
FUNCTION = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:amaris-staging-csv-archive"
SOURCE = f"amaris-csv-fixture-{ACCOUNT}-{REGION}"
ARCHIVE = f"amaris-csv-archive-{ACCOUNT}-{REGION}"


def call(*args, timeout=38):
    result = subprocess.run(
        ["aws", "--region", REGION, "--no-cli-pager", "--output", "json", *args],
        check=False, capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode:
        # Never print signed headers, request details, payloads or identifiers from AWS errors.
        error = next((name for name in (
            "AccessDenied", "Forbidden", "NoSuchKey", "404", "403", "ResourceNotFoundException",
        ) if name in result.stderr), "OtherAWSFailure")
        raise RuntimeError(f"{args[0]} {args[1]} failed: {error}")
    return json.loads(result.stdout) if result.stdout else {}


def wait_until_notice(queue, topic, reference, expected_subject, expected_body):
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        result = call(
            "sqs", "receive-message", "--queue-url", queue, "--wait-time-seconds", "10",
            "--max-number-of-messages", "10", "--visibility-timeout", "20",
        )
        for item in result.get("Messages", []):
            envelope = json.loads(item["Body"])
            if envelope.get("TopicArn") != topic or f"Reference: {reference}" not in envelope.get("Message", ""):
                continue
            assert envelope["Subject"] == expected_subject
            assert expected_body in envelope["Message"]
            assert ".csv" not in envelope["Message"] and "synthetic_row" not in envelope["Message"]
            call("sqs", "delete-message", "--queue-url", queue, "--receipt-handle", item["ReceiptHandle"])
            return
    raise AssertionError("Timed out waiting for the synthetic SNS subscription")


def run():
    assert os.environ.get("AWS_REGION") == REGION
    assert call("sts", "get-caller-identity")["Account"] == ACCOUNT
    (stack,) = call("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"]
    assert stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
    assert {"Environment": "staging", "Scope": "synthetic-csv-only"}.items() <= {
        tag["Key"]: tag["Value"] for tag in stack["Tags"]
    }.items()
    outputs = {value["OutputKey"]: value["OutputValue"] for value in stack["Outputs"]}
    assert outputs["StagingCSVInputBucket"] == SOURCE and outputs["PrivateArchiveBucket"] == ARCHIVE
    assert outputs["ApprovedFailureInvocationTarget"] == FUNCTION
    topic, queue = outputs["NotificationTopic"], outputs["SyntheticInboxURL"]
    assert topic.startswith(f"arn:aws:sns:{REGION}:{ACCOUNT}:")
    assert queue.startswith(f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/")
    subscriptions = call("sns", "list-subscriptions-by-topic", "--topic-arn", topic)["Subscriptions"]
    assert len(subscriptions) == 1 and subscriptions[0]["Protocol"] == "sqs"
    for bucket in (SOURCE, ARCHIVE):
        status = call("s3api", "get-public-access-block", "--bucket", bucket, "--expected-bucket-owner", ACCOUNT)
        assert all(status["PublicAccessBlockConfiguration"].values())
        assert call("s3api", "get-bucket-versioning", "--bucket", bucket,
                    "--expected-bucket-owner", ACCOUNT)["Status"] == "Enabled"

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        nonce = uuid.uuid4().hex
        data = b"test_column\nsynthetic_row\n"
        (path / "fixture.csv").write_bytes(data)
        key = f"csv-canary/fixture-{nonce}.csv"
        version = call("s3api", "put-object", "--bucket", SOURCE, "--key", key, "--expected-bucket-owner", ACCOUNT,
                       "--content-type", "text/csv", "--body", str(path / "fixture.csv")).get("VersionId")
        assert version not in (None, "null", "")
        ref = hashlib.sha256(json.dumps([SOURCE, key, version]).encode()).hexdigest()
        archive_key = f"csv-backups/{ref}.csv"
        wait_until_notice(
            queue, topic, ref, "[STAGING] Amaris CSV backup: backed up",
            "the encrypted copy passed checksum verification",
        )
        header = call("s3api", "head-object", "--bucket", ARCHIVE, "--key", archive_key,
                      "--checksum-mode", "ENABLED", "--expected-bucket-owner", ACCOUNT)
        assert header["ServerSideEncryption"] == "AES256"
        assert header["ChecksumSHA256"] == base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
        assert header["VersionId"] not in ("null", "")
        call("s3api", "get-object", "--bucket", ARCHIVE, "--key", archive_key, "--expected-bucket-owner", ACCOUNT,
             str(path / "verified.csv"))
        assert (path / "verified.csv").read_bytes() == data
        try:
            call("s3api", "head-object", "--bucket", ARCHIVE, "--key", archive_key, "--no-sign-request")
        except RuntimeError as exc:
            assert any(value in str(exc) for value in ("403", "Forbidden", "AccessDenied"))
        else:
            raise AssertionError("Unauthenticated archive access was not denied")
        print("CSV_S3_EVENT_LAMBDA_PRIVATE_VERSION_AND_SNS_SUCCESS_VERIFIED", flush=True)

        failure = {"kind": "django-csv-upload-failed", "reference": nonce, "reason": "storage_unavailable"}
        (path / "failure.json").write_text(json.dumps(failure))
        invocation = call("lambda", "invoke", "--function-name", FUNCTION, "--invocation-type", "RequestResponse",
                          "--payload", f"fileb://{path / 'failure.json'}", str(path / "lambda.json"))
        assert not invocation.get("FunctionError") and json.loads((path / "lambda.json").read_text()) == {"failures": 1}
        wait_until_notice(
            queue, topic, nonce, "[STAGING] Amaris CSV backup: upload failed",
            "The application could not save the CSV to S3.",
        )
        print("CSV_FAILURE_CONTRACT_AND_SNS_REASON_VERIFIED_WITHOUT_EMAIL", flush=True)


if __name__ == "__main__":
    run()
