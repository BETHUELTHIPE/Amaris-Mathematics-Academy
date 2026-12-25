import importlib.util
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PATH = Path(__file__).resolve().parents[2] / "deploy/aws/staging_servers.py"
SPEC = importlib.util.spec_from_file_location("staging_servers", PATH)
servers = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(servers)

QUEUE_HOST = "amaris-ecs-staging-private-16gib"
OLD_HOST = "amaris-ecs-staging-replaced-example"
servers.REPLACED = {OLD_HOST}


def clients(state="running", busy=(), public=(), names=None):
    names = sorted(names or set(servers.NEEDED) | servers.REPLACED)
    instances = [
        {
            "InstanceId": f"i-{n}",
            "InstanceType": "t4g.large",
            "State": {"Name": state},
            "Tags": [{"Key": "Name", "Value": n}],
            **({"PublicIpAddress": "192.0.2.1"} if n in public else {}),
        }
        for n in names
    ]
    ec2, ecs = MagicMock(), MagicMock()
    ec2.get_paginator.return_value.paginate.return_value = [{"Reservations": [{"Instances": instances}]}]
    ecs.get_paginator.return_value.paginate.side_effect = lambda **kw: [
        {"containerInstanceArns": ["a"] if kw["status"] == "ACTIVE" else []}
    ]
    ecs.describe_container_instances.return_value = {
        "containerInstances": [
            {"ec2InstanceId": f"i-{n}", "runningTasksCount": int(n in busy), "pendingTasksCount": 0} for n in names
        ]
    }
    return ec2, ecs


class StagingServersTest(unittest.TestCase):
    def test_stop_idle_stops_only_the_replaced_servers(self):
        ec2, ecs = clients()
        servers.main(["stop-idle"], ec2, ecs)
        stopped = ec2.stop_instances.call_args.kwargs["InstanceIds"]
        self.assertEqual(sorted(stopped), sorted(f"i-{n}" for n in servers.REPLACED))
        self.assertNotIn(f"i-{QUEUE_HOST}", stopped)

    def test_stop_idle_refuses_when_a_replaced_server_is_in_use(self):
        for options in ({"busy": {OLD_HOST}}, {"public": {OLD_HOST}}):
            with self.subTest(options):
                ec2, ecs = clients(**options)
                with self.assertRaises(servers.Refused):
                    servers.main(["stop-idle"], ec2, ecs)
                ec2.stop_instances.assert_not_called()

    def test_start_leaves_the_replaced_servers_off(self):
        ec2, ecs = clients(state="stopped")
        servers.main(["start"], ec2, ecs)
        self.assertEqual(
            sorted(ec2.start_instances.call_args.kwargs["InstanceIds"]), sorted(f"i-{n}" for n in servers.NEEDED)
        )

    def test_start_refuses_when_a_needed_server_is_missing(self):
        ec2, ecs = clients(state="stopped", names=set(servers.NEEDED) - {QUEUE_HOST})
        with self.assertRaises(servers.Refused):
            servers.main(["start"], ec2, ecs)
        ec2.start_instances.assert_not_called()

    def test_report_changes_nothing(self):
        ec2, ecs = clients()
        servers.main(["report"], ec2, ecs)
        ec2.stop_instances.assert_not_called()
        ec2.start_instances.assert_not_called()


if __name__ == "__main__":
    unittest.main()
