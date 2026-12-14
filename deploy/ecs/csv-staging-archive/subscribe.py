"""One approved public contact on the isolated Stockholm synthetic CSV SNS topic."""
import hashlib
import re
from pathlib import Path

from acceptance import ACCOUNT, REGION, STACK, call

EXPECTED_CONTACT_SHA256 = "dff017c2f812483ad01fbb1988d70e420ffd574b53b88c51a1c97d6a4f314d8d"


def recipient():
    brand = Path("frontend/lib/brand.ts").read_text()
    emails = set(re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", brand))
    (email,) = [e for e in emails if hashlib.sha256(e.casefold().encode()).hexdigest() == EXPECTED_CONTACT_SHA256]
    return email.casefold()


def run():
    email = recipient()
    assert call("sts", "get-caller-identity")["Account"] == ACCOUNT
    (stack,) = call("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"]
    assert stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
    assert {"Environment": "staging", "Scope": "synthetic-csv-only"}.items() <= {
        field["Key"]: field["Value"] for field in stack["Tags"]
    }.items()
    topic, = [entry["OutputValue"] for entry in stack["Outputs"] if entry["OutputKey"] == "NotificationTopic"]
    assert topic.startswith(f"arn:aws:sns:{REGION}:{ACCOUNT}:")
    rows = call("sns", "list-subscriptions-by-topic", "--topic-arn", topic)["Subscriptions"]
    assert all(row["Protocol"] == "sqs" or (
        row["Protocol"] == "email" and row["Endpoint"].casefold() == email
    ) for row in rows)
    matches = [row for row in rows if row["Protocol"] == "email" and row["Endpoint"].casefold() == email]
    assert len(matches) <= 1
    if not matches:
        call("sns", "subscribe", "--topic-arn", topic, "--protocol", "email", "--notification-endpoint", email)
        rows = call("sns", "list-subscriptions-by-topic", "--topic-arn", topic)["Subscriptions"]
        matches = [row for row in rows if row["Protocol"] == "email" and row["Endpoint"].casefold() == email]
        assert len(matches) == 1
        print("CSV_SNS_CONFIRMATION_REQUESTED_FOR_APPROVED_CONTACT", flush=True)
    else:
        print("CSV_SNS_SUBSCRIPTION_ALREADY_EXISTS_NO_DUPLICATE_REQUEST", flush=True)
    arn = matches[0]["SubscriptionArn"]
    if arn.startswith(f"arn:aws:sns:{REGION}:{ACCOUNT}:"):
        print("CSV_SNS_CONTACT_CONFIRMED", flush=True)
    else:
        assert arn.casefold().replace(" ", "") == "pendingconfirmation"
        print("CSV_SNS_CONTACT_CONFIRMATION_PENDING", flush=True)


if __name__ == "__main__":
    run()
