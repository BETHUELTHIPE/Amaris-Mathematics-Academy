from copy import deepcopy
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock
import wake

IDS = ["i-00000000000000001", "i-00000000000000002"]
ORIGIN = "https://51.20.206.175"
NOW = datetime(2026, 12, 15, 9, tzinfo=timezone.utc)  # 11:00 SAST


class WakeTests(unittest.TestCase):
    def setUp(self):
        self.hosts = [{"InstanceId": i, "VpcId": "synthetic", "RootDeviceType": "ebs",
                       "State": {"Name": "stopped"}, "SourceDestCheck": True,
                       "NetworkInterfaces": [{"NetworkInterfaceId": "eni-" + i}],
                       "Tags": [{"Key": "AmarisStagingPowerRole", "Value": "web"}]} for i in IDS]
        self.service = {"serviceArn": "arn:aws:ecs:eu-north-1:110156539003:service/"
                                       "amaris-ecs-staging/amaris-web-staging-stateless",
                        "status": "ACTIVE", "launchType": "EC2", "desiredCount": 0,
                        "pendingCount": 0, "runningCount": 0,
                        "deployments": [{"rolloutState": "COMPLETED"}]}
        self.route_state, self.asg, self.addresses = [], [], []
        self.account = {"Account": wake.ACCOUNT}
        self.log = []
        self.https = Mock()

    def call(self, *args, **kwargs):
        del kwargs
        kind = args[:2]
        self.log.append(kind)
        if kind == ("ec2", "start-instances"):
            for row in self.hosts:
                row["State"]["Name"] = "running"
        if kind == ("ecs", "update-service"):
            self.service["desiredCount"] = self.service["runningCount"] = 2
        data = {
            ("sts", "get-caller-identity"): self.account,
            ("ec2", "describe-instances"): {"Reservations": [{"Instances": self.hosts}]},
            ("ec2", "describe-addresses"): {"Addresses": self.addresses},
            ("ec2", "describe-route-tables"): {"RouteTables": [{"Routes": self.route_state}]},
            ("autoscaling", "describe-auto-scaling-instances"): {"AutoScalingInstances": self.asg},
            ("ecs", "describe-services"): {"failures": [], "services": [self.service]},
        }
        return deepcopy(data.get(kind))

    def run_wake(self, apply=True, at=NOW):
        return wake.wake(self.call, IDS, ORIGIN, at, apply, self.https)

    def assert_no_writes(self):
        self.assertNotIn(("ec2", "start-instances"), self.log)
        self.assertNotIn(("ecs", "update-service"), self.log)

    def test_wake_starts_ec2_before_restoring_services(self):
        self.assertEqual(self.run_wake(), {"mode": "wake", "hosts_started": 2,
                                         "web_replicas": 2, "https_login": 200})
        self.assertLess(self.log.index(("ec2", "start-instances")), self.log.index(("ecs", "update-service")))
        self.https.assert_called_once_with(ORIGIN)

    def test_observe_never_mutates(self):
        self.assertEqual(self.run_wake(False)["hosts_to_start"], 2)
        self.assert_no_writes()

    def test_healthy_repeat_leaves_resources_unchanged(self):
        self.run_wake()
        self.log.clear()
        self.assertEqual(self.run_wake()["hosts_started"], 0)
        self.assert_no_writes()

    def test_reject_night_before_contacting_aws(self):
        for hour in (1, 7, 19, 22):
            with self.subTest(hour=hour), self.assertRaisesRegex(ValueError, "10:00"):
                self.run_wake(at=NOW.replace(hour=hour))
        self.assertEqual(self.log, [])

    def test_gateway_and_nat_never_started(self):
        for container, value in ((self.addresses, {"InstanceId": IDS[0]}),
                                 (self.route_state, {"InstanceId": IDS[0]}),
                                 (self.route_state, {"NetworkInterfaceId": "eni-" + IDS[0]}),
                                 (self.asg, {"InstanceId": IDS[0]})):
            container.append(value)
            with self.assertRaises(ValueError):
                self.run_wake()
            container.clear()
        self.assert_no_writes()

    def test_missing_tag_aborts(self):
        self.hosts[0]["Tags"] = []
        with self.assertRaisesRegex(ValueError, "eligible"):
            self.run_wake()
        self.assert_no_writes()

    def test_wrong_account_aborts(self):
        self.account["Account"] = "000000000000"
        with self.assertRaisesRegex(ValueError, "account"):
            self.run_wake()
        self.assert_no_writes()

    def test_deployment_in_progress_aborts_before_start(self):
        self.service["deployments"][0]["rolloutState"] = "IN_PROGRESS"
        with self.assertRaisesRegex(ValueError, "stable"):
            self.run_wake()
        self.assert_no_writes()

    def test_refuse_unknown_origin(self):
        with self.assertRaisesRegex(ValueError, "Unapproved"):
            wake.wake(self.call, IDS, "https://example.invalid", NOW, True, self.https)
        self.assertEqual(self.log, [])

    def test_no_success_when_https_fails(self):
        self.https.side_effect = OSError("synthetic HTTPS failure")
        with self.assertRaisesRegex(OSError, "synthetic HTTPS"):
            self.run_wake()
