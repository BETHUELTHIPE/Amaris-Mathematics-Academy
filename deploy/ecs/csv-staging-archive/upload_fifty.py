"""Generate and exercise one approved 50-learner synthetic CSV through the Stockholm sandbox."""
import base64
import csv
import hashlib
import io
import json
import os
import tempfile
from datetime import date
from pathlib import Path

from acceptance import ACCOUNT, ARCHIVE, REGION, SOURCE, STACK, call, wait_until_notice
from subscribe import recipient

KEY = "csv-canary/academic-50-student-fixture-20261214.csv"
HEADERS = [
    "first_name", "last_name", "date_of_birth", "grade", "learner_email", "learner_cell",
    "parent_name", "parent_email", "parent_cell",
]
FIRST_NAMES = ("Naledi", "Thabo", "Lerato", "Kamo", "Mpho", "Ayanda", "Imani", "Karabo", "Bokang", "Lesedi")
LAST_NAMES = ("Molobi", "Ndlazi", "Motsiri", "Mathebe", "Sithole")


def generate():
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(HEADERS)
    for i in range(50):
        birthday = date(1999 + i % 9, 1 + (i * 7) % 12, 1 + (i * 13) % 28)
        writer.writerow([
            FIRST_NAMES[i % 10], LAST_NAMES[i // 10], birthday.isoformat(),
            ("CET Grade 12", "CET Level 4")[i % 2],
            f"amaris-fixture-learner-{i + 1:02d}@example.test", "", "", "", "",
        ])
    blob = output.getvalue().encode("utf-8")
    assert validate(blob) == 50
    return blob


def validate(blob):
    reader = csv.DictReader(io.StringIO(blob.decode("utf-8"), newline=""))
    assert reader.fieldnames == HEADERS
    rows = list(reader)
    assert len({r["learner_email"] for r in rows}) == len(rows)
    for r in rows:
        assert r["first_name"] and r["last_name"]
        assert date.fromisoformat(r["date_of_birth"]) <= date(2008, 12, 14)
        assert r["grade"] in {"CET Grade 12", "CET Level 4"}
        assert r["learner_email"].endswith("@example.test")
        assert not any(r[f] for f in ("learner_cell", "parent_name", "parent_email", "parent_cell"))
    return len(rows)


def run():
    assert os.environ.get("AWS_REGION") == REGION
    assert call("sts", "get-caller-identity")["Account"] == ACCOUNT
    (stack,) = call("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"]
    tags = {x["Key"]: x["Value"] for x in stack["Tags"]}
    assert tags.get("Environment") == "staging" and tags.get("Scope") == "synthetic-csv-only"
    assert stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
    outs = {x["OutputKey"]: x["OutputValue"] for x in stack["Outputs"]}
    assert outs["StagingCSVInputBucket"] == SOURCE and outs["PrivateArchiveBucket"] == ARCHIVE
    topic, queue = outs["NotificationTopic"], outs["SyntheticInboxURL"]
    assert topic.startswith(f"arn:aws:sns:{REGION}:{ACCOUNT}:")
    assert queue.startswith(f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/")
    subscriptions = call("sns", "list-subscriptions-by-topic", "--topic-arn", topic)["Subscriptions"]
    email = recipient()
    assert len(subscriptions) == 2
    assert sum(row["Protocol"] == "sqs" for row in subscriptions) == 1
    assert sum(row["Protocol"] == "email" and row["Endpoint"].casefold() == email and
               row["SubscriptionArn"].startswith(f"arn:aws:sns:{REGION}:{ACCOUNT}:") for row in subscriptions) == 1

    data = generate()
    checksum = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "fixture.csv").write_bytes(data)
        uploaded = call(
            "s3api", "put-object", "--bucket", SOURCE, "--key", KEY, "--expected-bucket-owner", ACCOUNT,
            "--if-none-match", "*", "--checksum-sha256", checksum, "--content-type", "text/csv",
            "--body", str(path / "fixture.csv"),
        )
        version = uploaded.get("VersionId")
        assert version not in (None, "null", "")
        ref = hashlib.sha256(json.dumps([SOURCE, KEY, version]).encode()).hexdigest()
        print(f"CSV_50_STUDENT_TEST_REFERENCE={ref}", flush=True)
        wait_until_notice(queue, topic, ref, "[STAGING] Amaris CSV backup: backed up",
                          "the encrypted copy passed checksum verification")
        target = f"csv-backups/{ref}.csv"
        archived = call("s3api", "head-object", "--bucket", ARCHIVE, "--key", target, "--checksum-mode", "ENABLED",
                        "--expected-bucket-owner", ACCOUNT)
        assert archived["ChecksumSHA256"] == checksum and archived["ServerSideEncryption"] == "AES256"
        assert archived["VersionId"] not in ("null", "")
        call("s3api", "get-object", "--bucket", ARCHIVE, "--key", target,
             "--expected-bucket-owner", ACCOUNT, str(path / "checked.csv"))
        result = (path / "checked.csv").read_bytes()
        assert result == data and validate(result) == 50
        try:
            call("s3api", "head-object", "--bucket", ARCHIVE, "--key", target, "--no-sign-request")
        except RuntimeError as exc:
            assert any(reason in str(exc) for reason in ("403", "Forbidden", "AccessDenied"))
        else:
            raise AssertionError("Unsigned archive access was unexpectedly allowed")
        print("CSV_50_STUDENT_PRIVATE_ARCHIVE_AND_SNS_VERIFIED", flush=True)


if __name__ == "__main__":
    run()
