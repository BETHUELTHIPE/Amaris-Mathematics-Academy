"""Exercise the exact inline Lambda source with only synthetic AWS clients."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest
from unittest.mock import Mock

path = Path(__file__).with_name("template.yml")
text = path.read_text()
inline = text.split("        ZipFile: |\n", 1)[1].split("\n  IdleRule:", 1)[0]
module = {}
exec(compile("\n".join(line[10:] for line in inline.splitlines()), str(path), "exec"), module)
NOW = datetime(2026, 12, 15, 12, 42, tzinfo=timezone.utc)
HOST = "i-00000000000000001"


class IdleStopTests(unittest.TestCase):
    def setUp(self):
        self.ec2, self.scaling, self.ecs, self.cw = [Mock() for _ in range(4)]
        self.host = {
            "InstanceId": HOST, "State": {"Name": "running"},
            "RootDeviceType": "ebs", "LaunchTime": NOW - timedelta(hours=1),
            "Tags": [{"Key": "Environment", "Value": "staging"},
                     {"Key": "AmarisIdleStop", "Value": "enabled"}],
        }
        self.ec2.describe_instances.return_value = {"Reservations": [{"Instances": [self.host]}]}
        self.ec2.stop_instances.return_value = {"StoppingInstances": [
            {"InstanceId": HOST, "CurrentState": {"Name": "stopping"}}]}
        self.scaling.describe_auto_scaling_instances.return_value = {"AutoScalingInstances": []}
        self.ecs.get_paginator.return_value.paginate.return_value = [{"clusterArns": []}]
        self.samples = {
            "Timestamps": [NOW - timedelta(minutes=n) for n in range(3, 33)],
            "Values": [1] * 30, "Id": "idle", "StatusCode": "Complete"}
        self.cw.get_metric_data.return_value = {"MetricDataResults": [self.samples]}

    def evaluate(self, apply=False, instances=(HOST,)):
        return module["run"](self.ec2, self.scaling, self.ecs, self.cw, instances, apply, NOW)

    def test_observe_and_apply(self):
        self.assertEqual(self.evaluate(), [(HOST, "would_stop")])
        self.ec2.stop_instances.assert_not_called()
        self.assertEqual(self.evaluate(True), [(HOST, "stop_accepted")])
        self.ec2.stop_instances.assert_called_once_with(InstanceIds=[HOST])
        window = self.cw.get_metric_data.call_args.kwargs
        self.assertEqual(window["EndTime"] - window["StartTime"], timedelta(minutes=30))

    def test_each_incomplete_or_busy_signal_fails_closed(self):
        for field, value in (
            ("Values", [1] * 29), ("Values", [1] * 29 + [0]),
            ("Values", [1] * 29 + [float("nan")]), ("StatusCode", "PartialData"),
            ("Timestamps", [NOW - timedelta(minutes=n) for n in range(5, 35)]),
            ("Timestamps", self.samples["Timestamps"][:29] + self.samples["Timestamps"][:1]),
        ):
            with self.subTest(field=field):
                original = self.samples[field]
                self.samples[field] = value
                self.assertEqual(self.evaluate(True), [(HOST, "idle_not_proven")])
                self.samples[field] = original
        self.ec2.stop_instances.assert_not_called()

    def test_no_scan_without_explicit_allowlist(self):
        self.assertEqual(self.evaluate(True, instances=()), [])
        self.ec2.describe_instances.assert_not_called()

    def test_production_optout_and_managed_tag(self):
        for key, value in (("Environment", "production"), ("AmarisKeepRunning", ""),
                           ("aws:autoscaling:groupName", "example")):
            self.host["Tags"].append({"Key": key, "Value": value})
            self.assertEqual(self.evaluate(True), [(HOST, "not_eligible")])
            self.host["Tags"].pop()
        self.ec2.stop_instances.assert_not_called()

    def test_no_stop_after_recent_start(self):
        self.host["LaunchTime"] = NOW - timedelta(minutes=31)
        self.assertEqual(self.evaluate(True), [(HOST, "not_eligible")])
        self.ec2.stop_instances.assert_not_called()

    def test_autoscaling_without_tag(self):
        self.scaling.describe_auto_scaling_instances.return_value = {
            "AutoScalingInstances": [{"InstanceId": HOST}]}
        self.assertEqual(self.evaluate(True), [(HOST, "autoscaling_protected")])
        self.ec2.stop_instances.assert_not_called()

    def test_draining_ecs_host_without_tag(self):
        def paginator(name):
            result = Mock()
            if name == "list_clusters":
                result.paginate.return_value = [{"clusterArns": ["synthetic"]}]
            else:
                def pages(**kw):
                    return [{"containerInstanceArns": ["synthetic"] if kw["status"] == "DRAINING" else []}]
                result.paginate.side_effect = pages
            return result
        self.ecs.get_paginator.side_effect = paginator
        self.assertEqual(self.evaluate(True), [(HOST, "ecs_protected")])
        self.ec2.stop_instances.assert_not_called()

    def test_aws_read_error_cannot_become_idle(self):
        self.cw.get_metric_data.side_effect = RuntimeError("synthetic")
        with self.assertRaises(RuntimeError):
            self.evaluate(True)
        self.ec2.stop_instances.assert_not_called()

    def test_revalidation_stops_nothing_after_keep_running_tag(self):
        original = self.ec2.describe_instances.return_value
        changed = dict(self.host, Tags=self.host["Tags"] + [{"Key": "AmarisKeepRunning", "Value": "yes"}])
        self.ec2.describe_instances.side_effect = [original, {"Reservations": [{"Instances": [changed]}]}]
        self.assertEqual(self.evaluate(True), [(HOST, "eligibility_changed")])
        self.ec2.stop_instances.assert_not_called()

    def test_one_stop_per_invocation(self):
        self.assertEqual(self.evaluate(True, instances=(HOST, "i-00000000000000002")),
                         [(HOST, "stop_accepted")])
        self.ec2.stop_instances.assert_called_once()

    def test_region_and_account_lock(self):
        ctx = Mock(invoked_function_arn="arn:aws:lambda:us-east-1:100000000000:function:example")
        with self.assertRaisesRegex(RuntimeError, "Stockholm"):
            module["lambda_handler"]({}, ctx)


if __name__ == "__main__":
    unittest.main()
