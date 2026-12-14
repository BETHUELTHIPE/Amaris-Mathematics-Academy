"""One authorized Stockholm SES acceptance. Never re-upload an existing canary."""
import base64
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from acceptance import ACCOUNT, ARCHIVE, REGION, SOURCE, STACK
from archive import SES_ADMIN, SES_FIXTURE_SHA
from attachment_fixture_source import tutor_fixture_bytes
from subscribe import recipient

APPROVAL = "Sentinel_a10e04f43618819199a3d93fab668c39"
FUNCTION = "amaris-staging-csv-archive"


def main():
    assert os.environ.get("AWS_REGION") == REGION and recipient() == SES_ADMIN
    assert boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT
    ses = boto3.client("sesv2", region_name=REGION)
    assert ses.get_account()["SendingEnabled"]
    assert ses.get_email_identity(EmailIdentity=SES_ADMIN)["VerifiedForSendingStatus"], "SES identity is not verified"

    cf = boto3.client("cloudformation", region_name=REGION)
    (stack,) = cf.describe_stacks(StackName=STACK)["Stacks"]
    assert stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE"}
    assert {("Environment", "staging"), ("Scope", "synthetic-csv-only")} <= {
        (row["Key"], row["Value"]) for row in stack["Tags"]
    }
    assert stack["StackId"].startswith(f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{STACK}/")
    outputs = {v["OutputKey"]: v["OutputValue"] for v in stack["Outputs"]}
    assert outputs["StagingCSVInputBucket"] == SOURCE and outputs["PrivateArchiveBucket"] == ARCHIVE
    params = {r["ParameterKey"]: r["ParameterValue"] for r in stack.get("Parameters", [])}
    assert params.get("SesRecipient", "") in {"", SES_ADMIN}
    key = "csv-ses-canary/" + hashlib.sha256(APPROVAL.encode()).hexdigest()[:32] + ".csv"
    assert params.get("SesCanaryKey", "") in {"", key}
    here = Path(__file__).parent
    generated = Path("/tmp/amaris-ses-acceptance-stack.yml")
    subprocess.run(["python", str(here / "build_template.py"), str(generated)], check=True)
    s3 = boto3.client("s3", region_name=REGION)
    before_policy = json.loads(s3.get_bucket_policy(Bucket=SOURCE, ExpectedBucketOwner=ACCOUNT)["Policy"])
    assert any(rule["Effect"] == "Deny" and
               rule.get("Condition", {}).get("Bool", {}).get("aws:SecureTransport") == "false"
               for rule in before_policy["Statement"])
    if params.get("SesRecipient") != SES_ADMIN or params.get("SesCanaryKey") != key:
        change = cf.create_change_set(
            StackName=STACK, ChangeSetName=f"ses-canary-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
            ChangeSetType="UPDATE", TemplateBody=generated.read_text(), Capabilities=["CAPABILITY_IAM"],
            Parameters=[{"ParameterKey": "AdminEmail", "UsePreviousValue": True},
                        {"ParameterKey": "SesRecipient", "ParameterValue": SES_ADMIN},
                        {"ParameterKey": "SesCanaryKey", "ParameterValue": key}],
        )["Id"]
        cf.get_waiter("change_set_create_complete").wait(ChangeSetName=change, WaiterConfig={"Delay": 5, "MaxAttempts": 25})
        plan = cf.describe_change_set(ChangeSetName=change)
        assert not plan.get("NextToken")
        changes = [r["ResourceChange"] for r in plan["Changes"]]
        print("SES_CHANGE_PLAN", json.dumps([
            {k: r.get(k) for k in ("LogicalResourceId", "Action", "Replacement", "Scope")}
            | {"targets": [{k: v.get("Target", {}).get(k) for k in ("Attribute", "Name", "RequiresRecreation")}
                           for v in r.get("Details", [])]}
            for r in changes
        ]), flush=True)
        assert changes and all(
            r["LogicalResourceId"] in {"Source", "BackupRole", "BackupFunction", "RequireSourceTLS"}
            and r["Action"] == "Modify" and r.get("Replacement") == "False"
            and all(d.get("Target", {}).get("RequiresRecreation") == "Never" for d in r.get("Details", []))
            and (r["LogicalResourceId"] != "RequireSourceTLS" or
                 all(d.get("Target", {}).get("Name") == "PolicyDocument" and d.get("Evaluation") == "Dynamic"
                     for d in r.get("Details", [])))
            for r in changes
        ), "Unexpected CloudFormation change; not executed"
        cf.execute_change_set(ChangeSetName=change)
        cf.get_waiter("stack_update_complete").wait(StackName=STACK, WaiterConfig={"Delay": 10, "MaxAttempts": 40})

    cfg = boto3.client("lambda", region_name=REGION).get_function_configuration(FunctionName=FUNCTION)
    assert cfg["Environment"]["Variables"].get("SES_RECIPIENT") == SES_ADMIN
    assert cfg["Environment"]["Variables"].get("SES_CANARY_KEY") == key
    after_policy = json.loads(s3.get_bucket_policy(Bucket=SOURCE, ExpectedBucketOwner=ACCOUNT)["Policy"])
    assert before_policy == after_policy, "Existing source-bucket TLS policy changed"
    triggers = s3.get_bucket_notification_configuration(Bucket=SOURCE, ExpectedBucketOwner=ACCOUNT)
    canonical = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FUNCTION}"
    strip_latest = lambda arn: arn.removesuffix(":$LATEST")
    assert strip_latest(cfg["FunctionArn"]) == canonical
    checks = []
    for item in triggers.get("LambdaFunctionConfigurations", []):
        # CloudFormation's API uses S3Key and Boto3 uses Key, with lowercase
        # filter names in normal readbacks. Normalize names, not filter values.
        filt = item.get("Filter", {})
        rules = filt.get("Key", filt.get("S3Key", {})).get("FilterRules", [])
        by_name = {r["Name"].casefold(): r["Value"] for r in rules}
        checks.append((strip_latest(item["LambdaFunctionArn"]) == canonical,
                       "s3:ObjectCreated:*" in item.get("Events", []),
                       by_name.get("prefix"), by_name.get("suffix")))
    print("SES_TRIGGER_READBACK", checks, flush=True)
    assert (True, True, "csv-ses-canary/", ".csv") in checks, "Expected staging SES S3 event missing"
    assert (True, True, "csv-canary/", ".csv") in checks, "Legacy staging CSV event missing"

    raw = tutor_fixture_bytes()
    assert hashlib.sha256(raw).hexdigest() == SES_FIXTURE_SHA
    checksum = base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii")
    source = {"Bucket": SOURCE, "Key": key, "ExpectedBucketOwner": ACCOUNT}
    try:
        s3.head_object(**source)
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in {"404", "NotFound", "NoSuchKey"}:
            raise
        try:
            s3.put_object(**source, Body=raw, ContentType="text/csv", ChecksumSHA256=checksum,
                          ServerSideEncryption="AES256", IfNoneMatch="*")
        except ClientError as put_err:
            if put_err.response["Error"]["Code"] not in {"412", "PreconditionFailed"}:
                raise
    head = s3.head_object(**source, ChecksumMode="ENABLED")
    assert head["ChecksumSHA256"] == checksum and head["ServerSideEncryption"] == "AES256"
    version = head["VersionId"]
    assert version not in {"", "null"}
    ref = hashlib.sha256(json.dumps([SOURCE, key, version]).encode()).hexdigest()
    logs = boto3.client("logs", region_name=REGION)
    for _ in range(24):
        observed = logs.filter_log_events(
            logGroupName=f"/aws/lambda/{FUNCTION}",
            startTime=int(head["LastModified"].timestamp() * 1000) - 5000,
            filterPattern='"STAGING_SES_ATTACHMENT_ACCEPTED" "' + ref + '"',
        )["events"]
        if observed:
            assert len({r["eventId"] for r in observed}) == 1, "Multiple SES acceptance records"
            break
        time.sleep(5)
    else:
        raise RuntimeError("SES acceptance not observed; do not re-upload; reconcile CloudWatch and inbox")
    saved = s3.get_object(Bucket=ARCHIVE, Key=f"csv-backups/{ref}.csv",
                          ExpectedBucketOwner=ACCOUNT, ChecksumMode="ENABLED")
    with saved["Body"] as stream:
        assert stream.read(len(raw) + 1) == raw
    assert saved["ServerSideEncryption"] == "AES256" and saved["ChecksumSHA256"] == checksum
    print("STOCKHOLM_S3_EVENT_SES_ACCEPTED_EXACT_PRIVATE_ARCHIVE", flush=True)


if __name__ == "__main__":
    main()
