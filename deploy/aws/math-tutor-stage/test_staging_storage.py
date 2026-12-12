from copy import deepcopy
import unittest

from staging_storage import (
    ACCOUNT, AI_BUCKET, AI_REGION, FAMILY, INPUT_BUCKET, PARAMETER, PARAMETER_ARN,
    REGION, StorageConfigError, keyed, with_staging_storage,
)


class StagingStorageTests(unittest.TestCase):
    def setUp(self):
        self.bucket = "synthetic-staging-private-student-bucket"
        self.parameter = {"Name": PARAMETER, "ARN": PARAMETER_ARN, "Type": "String", "Value": self.bucket}
        self.definition = {
            "family": FAMILY,
            "taskDefinitionArn": f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{FAMILY}:49",
            "executionRoleArn": "fictional-role",
            "taskRoleArn": "fictional-role",
            "containerDefinitions": [
                {"name": "backend", "image": "fictional-backend", "environment": [
                    {"name": INPUT_BUCKET, "value": self.bucket},
                    {"name": "AMARIS_MATH_TUTOR_ENABLED", "value": "false"},
                ], "secrets": [{"name": "OTHER_SERVICE", "valueFrom": "fictional-reference"}]},
                {"name": "frontend", "image": "fictional-frontend"},
            ],
        }
        self.backend = self.definition["containerDefinitions"][0]

    def test_only_bucket_and_region_added_and_same_overlay_is_idempotent(self):
        original = deepcopy(self.definition)
        candidate = with_staging_storage(self.definition, self.parameter)
        copy_back = candidate["containerDefinitions"][0]
        changes = keyed(copy_back["environment"], "value")
        baseline = keyed(self.backend["environment"], "value")
        self.assertEqual(changes, {**baseline, AI_BUCKET: self.bucket, AI_REGION: REGION})
        copy_back["environment"] = deepcopy(self.backend["environment"])
        self.assertEqual(candidate, original)
        self.assertEqual(self.definition, original)
        candidate = with_staging_storage(self.definition, self.parameter)
        self.assertEqual(with_staging_storage(candidate, self.parameter), candidate)

    def test_wrong_source_scope_never_becomes_a_valid_task(self):
        for value in ("other-family", FAMILY + "-extra"):
            with self.subTest(value=value):
                bad = {**self.definition, "family": value}
                with self.assertRaises(StorageConfigError):
                    with_staging_storage(bad, self.parameter)
        self.definition["taskDefinitionArn"] = self.definition["taskDefinitionArn"].replace(REGION, "us-east-1")
        with self.assertRaises(StorageConfigError):
            with_staging_storage(self.definition, self.parameter)

    def test_parameter_must_be_the_exact_verified_name_account_region_and_type(self):
        for change in (
            {"Name": "/amaris/prod/math-tutor/s3-bucket"},
            {"ARN": PARAMETER_ARN.replace(REGION, "us-east-1")},
            {"ARN": PARAMETER_ARN.replace(ACCOUNT, "000000000000")},
            {"Type": "SecureString"},
            {"Value": "another-valid-bucket"},
            {"Value": "https://wrong.example.test/media"},
        ):
            with self.subTest(change=change), self.assertRaises(StorageConfigError):
                with_staging_storage(self.definition, {**self.parameter, **change})

    def test_preexisting_bucket_region_or_secret_conflict_is_never_overwritten(self):
        for name, value in ((AI_BUCKET, "different-bucket"), (AI_REGION, "us-west-2")):
            with self.subTest(name=name):
                self.backend["environment"].append({"name": name, "value": value})
                with self.assertRaises(StorageConfigError):
                    with_staging_storage(self.definition, self.parameter)
                self.backend["environment"].pop()
        self.backend["secrets"].append({"name": AI_BUCKET, "valueFrom": "fixture"})
        with self.assertRaises(StorageConfigError):
            with_staging_storage(self.definition, self.parameter)

    def test_feature_flags_stay_off_including_uninspectable_secret_bindings(self):
        for name in ("AMARIS_MATH_ACTIVITY_ENABLED", "AMARIS_MATH_TUTOR_PRESENCE_ENABLED",
                     "AMARIS_MATH_GUARDIAN_REPORTS_ENABLED"):
            with self.subTest(name=name):
                self.backend["environment"].append({"name": name, "value": "true"})
                with self.assertRaises(StorageConfigError):
                    with_staging_storage(self.definition, self.parameter)
                self.backend["environment"].pop()
        self.backend["secrets"].append({"name": "AMARIS_MATH_TUTOR_ENABLED", "valueFrom": "fixture"})
        with self.assertRaises(StorageConfigError):
            with_staging_storage(self.definition, self.parameter)

    def test_duplicate_environment_labels_are_rejected(self):
        self.backend["environment"].append({"name": INPUT_BUCKET, "value": self.bucket})
        with self.assertRaises(StorageConfigError):
            with_staging_storage(self.definition, self.parameter)


if __name__ == "__main__":
    unittest.main()
