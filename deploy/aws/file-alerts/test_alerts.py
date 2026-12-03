import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import Mock
from urllib.parse import quote_plus

from botocore.exceptions import ClientError
from notify import process

from deploy import desired_configuration, normalized

BUCKET = "private-bucket"
REGION = "eu-north-1"
KEY = "students/student-name/private-file.pdf"


def message(key, name="ObjectCreated:Put", identifier="fixture"):
    record = {
        "awsRegion": REGION,
        "eventSource": "aws:s3",
        "eventName": name,
        "eventTime": "2026-11-29T14:00:00Z",
        "s3": {
            "bucket": {"name": BUCKET, "arn": "arn:aws:s3:::private-bucket"},
            "object": {"key": quote_plus(key), "versionId": identifier},
        },
    }
    return {"messageId": identifier, "body": json.dumps({"Records": [record]})}


class NotificationTests(unittest.TestCase):
    def test_private_keys_are_omitted_and_duplicate_events_are_grouped(self):
        publish = Mock(return_value={"MessageId": "sns-id"})
        output = StringIO()
        with redirect_stdout(output):
            result = process(
                {"Records": [message(KEY), message(KEY)]},
                publish,
                {BUCKET: "Staging"},
                REGION,
            )
        self.assertEqual(result, {"batchItemFailures": []})
        publish.assert_called_once()
        summary = publish.call_args.kwargs["Message"]
        self.assertIn("MATHEMATICS · LEARNING · PROGRESS", summary)
        self.assertIn("27 Tshivhase Street", summary)
        self.assertIn("Staging | Students | File uploaded or replaced", summary)
        self.assertNotIn("student-name", summary + output.getvalue())
        self.assertNotIn("private-file.pdf", summary + output.getvalue())
        self.assertIn("1 event(s)", publish.call_args.kwargs["Subject"])

    def test_folder_markers_and_internal_objects_send_no_email(self):
        publish = Mock()
        process(
            {"Records": [message("tutors/"), message("manifests/aws-primary.json")]},
            publish,
            {BUCKET: "Staging"},
            REGION,
        )
        publish.assert_not_called()

    def test_sns_failure_retries_the_affected_queue_record(self):
        publish = Mock(
            side_effect=ClientError({"Error": {"Code": "Throttled"}}, "Publish")
        )
        result = process(
            {"Records": [message(KEY)]}, publish, {BUCKET: "Production"}, REGION
        )
        self.assertEqual(result, {"batchItemFailures": [{"itemIdentifier": "fixture"}]})

    def test_adding_notifications_keeps_existing_destinations(self):
        initial = {
            "EventBridgeConfiguration": {},
            "LambdaFunctionConfigurations": [
                {
                    "Id": "other",
                    "LambdaFunctionArn": "arn:example",
                    "Events": ["s3:ObjectCreated:Put"],
                    "Filter": {
                        "Key": {
                            "FilterRules": [
                                {"Name": "prefix", "Value": "another-folder/"}
                            ]
                        }
                    },
                },
            ],
        }
        result = desired_configuration(initial, "arn:queue")
        self.assertEqual(
            result["EventBridgeConfiguration"], initial["EventBridgeConfiguration"]
        )
        self.assertEqual(
            result["LambdaFunctionConfigurations"],
            initial["LambdaFunctionConfigurations"],
        )
        scopes = {
            row["Filter"]["Key"]["FilterRules"][0]["Value"]
            for row in result["QueueConfigurations"]
        }
        self.assertEqual(scopes, {"students/", "tutors/", "django-admin/"})
        self.assertEqual(
            normalized(desired_configuration(result, "arn:queue")), normalized(result)
        )
