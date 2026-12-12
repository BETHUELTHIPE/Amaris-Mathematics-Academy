import copy
import ipaddress
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from ecs_metrics_discovery import (
    CLUSTER_ARN, TASK_PREFIX, DEFINITION_PREFIX, SERVICE, CurrentTargets, select_targets, atomically_write_file,
)

NETWORKS=(ipaddress.IPv4Network('10.10.0.0/16'),)


def task(n,ip,**kw):
    values={"taskArn":TASK_PREFIX+f"{n:032x}","taskDefinitionArn":DEFINITION_PREFIX+"57","clusterArn":CLUSTER_ARN,
            "group":"service:"+SERVICE,"lastStatus":"RUNNING","desiredStatus":"RUNNING","healthStatus":"HEALTHY",
            "attachments":[{"type":"ElasticNetworkInterface","status":"ATTACHED","details":[{"name":"privateIPv4Address","value":ip}]}]}
    return dict(values,**kw)


class Tests(unittest.TestCase):
    def test_succeeds_during_blue_green(self):
        self.assertEqual(select_targets([task(n,f"10.10.0.{n}") for n in (5,1,7,2)],NETWORKS),
                         ("10.10.0.1","10.10.0.2","10.10.0.5","10.10.0.7"))

    def test_ignores_other_service_network_and_unhealthy_targets(self):
        self.assertEqual(select_targets([task(1,"10.10.0.2"),task(2,"10.10.0.3",group="service:production"),
            task(3,"10.12.0.3"),task(4,"127.0.0.1"),task(5,"10.10.0.5",healthStatus="UNHEALTHY"),
            task(6,"1.1.1.1"),task(7,"10.10.0.7",taskDefinitionArn=DEFINITION_PREFIX+"x")],NETWORKS),("10.10.0.2",))

    def test_refuses_excess_replicas(self):
        with self.assertRaises(ValueError):
            select_targets([task(n,f"10.10.0.{n}") for n in (1,2,3,4,5)],NETWORKS)

    def test_rotates_and_expires_on_aws_failure(self):
        t=[0]
        ecs=Mock()
        ecs.list_tasks.return_value={"taskArns":[TASK_PREFIX+f"{1:032x}"]}
        ecs.describe_tasks.return_value={"tasks":[task(1,"10.10.0.3")]}
        targets=CurrentTargets(ecs,NETWORKS,clock=lambda:t[0])
        self.assertEqual(targets.fetch(),("10.10.0.3",))
        t[0]=10
        self.assertEqual(targets.fetch(),("10.10.0.3",))
        self.assertEqual(ecs.list_tasks.call_count,1)
        t[0]=15
        ecs.describe_tasks.return_value={"tasks":[task(1,"10.10.0.4")]}
        self.assertEqual(targets.fetch(),("10.10.0.4",))
        t[0]=30
        ecs.list_tasks.side_effect=RuntimeError("private exception")
        self.assertEqual(targets.fetch(),("10.10.0.4",))
        t[0]=60
        self.assertEqual(targets.fetch(),())

    def test_scrape_config_targets_only_loopback(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"staging-django-targets.json"
            atomically_write_file(path,("10.10.0.4",))
            record,=json.loads(path.read_text())
            self.assertEqual(record["targets"],["127.0.0.1:8877"])
            self.assertEqual(record["labels"]["__metrics_path__"],"/replica/10.10.0.4/metrics")
            atomically_write_file(path,())
            self.assertEqual(json.loads(path.read_text()),[])
            self.assertFalse(path.with_name(path.name+".tmp").exists())


if __name__=="__main__":
    unittest.main()
