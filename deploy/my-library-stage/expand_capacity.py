"""Approved temporary My Library capacity expansion; never modify original hosts."""
import json
import time
from datetime import datetime, timezone
import boto3
from botocore.exceptions import ClientError

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
PURPOSE = "my-library-blue-green-r7g-20261214"
INSTANCE_TYPE = "r7g.large"
SOURCES = ("i-021b087be05ec786f", "i-0ebd8b7b27bd1e23d")
AMI = "ami-0e9583b04d7c7dada"
VPC = "vpc-0252538d2febd4641"
PROFILE = f"arn:aws:iam::{ACCOUNT}:instance-profile/amaris-aws-staging-StagingInstanceProfile-MNHwrlmnCzsj"

def main():
    if boto3.client("sts",region_name=REGION).get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Wrong account")
    ecs, ec2 = (boto3.client(name,region_name=REGION) for name in ("ecs","ec2"))
    svc = ecs.describe_services(cluster=CLUSTER,services=[SERVICE])["services"][0]
    assert svc["serviceName"] == SERVICE and svc["launchType"] == "EC2"
    assert svc["taskDefinition"].endswith("amaris-staging-admin-native-monitoring-full-candidate:8")
    assert (svc["desiredCount"],svc["runningCount"],svc["pendingCount"]) == (2,2,0)
    assert len(svc["deployments"]) == 1
    cfg = svc["deploymentConfiguration"]
    assert cfg["strategy"] == "BLUE_GREEN" and cfg["minimumHealthyPercent"] == 100
    assert cfg["deploymentCircuitBreaker"]["rollback"] and cfg["alarms"]["rollback"] and cfg["alarms"]["enable"]
    image = ec2.describe_images(ImageIds=[AMI])["Images"][0]
    assert image["OwnerId"] == "591542846629" and image["Architecture"] == "arm64"
    assert image["State"] == "available" and image["Name"].startswith("al2023-ami-ecs-hvm-")
    def instances(**kwargs):
        return [i for res in ec2.describe_instances(**kwargs)["Reservations"] for i in res["Instances"]]
    existing = instances(Filters=[{"Name":"tag:AmarisTemporaryRelease","Values":[PURPOSE,"my-library-blue-green-20261214"]},
                                  {"Name":"instance-state-name","Values":["pending","running","stopping","stopped"]}])
    if existing:
        raise RuntimeError("Temporary hosts already exist; inspect them before rerunning")
    source = {i["InstanceId"]:i for i in instances(InstanceIds=list(SOURCES))}
    requests = []
    for source_id in SOURCES:
        i = source[source_id]
        assert i["InstanceType"] == "t4g.xlarge" and i["Architecture"] == "arm64"
        assert i["VpcId"] == VPC and i["ImageId"] == AMI and i["State"]["Name"] == "running"
        assert i["IamInstanceProfile"]["Arn"] == PROFILE and not i.get("KeyName")
        assert any(t["Key"]=="Name" and t["Value"].startswith("amaris-ecs-staging-") for t in i["Tags"])
        assert len(i["BlockDeviceMappings"]) == 1
        volume = ec2.describe_volumes(VolumeIds=[i["BlockDeviceMappings"][0]["Ebs"]["VolumeId"]])["Volumes"][0]
        assert volume["Encrypted"] and volume["Size"] == 30 and volume["VolumeType"] == "gp3"
        subnet = ec2.describe_subnets(SubnetIds=[i["SubnetId"]])["Subnets"][0]
        assert subnet["VpcId"] == VPC and subnet["AvailableIpAddressCount"] >= 5
        userdata = """#!/bin/bash
set -e
mkdir -p /etc/ecs
cat >/etc/ecs/ecs.config <<'EOF'
ECS_CLUSTER=amaris-ecs-staging
ECS_ENABLE_TASK_IAM_ROLE=true
ECS_ENABLE_TASK_IAM_ROLE_NETWORK_HOST=true
ECS_ENABLE_AWSLOGS_EXECUTIONROLE_OVERRIDE=true
EOF
"""
        tags = [{"Key":"Name","Value":f"amaris-ecs-staging-my-library-temporary-{i['Placement']['AvailabilityZone'][-1]}"},
                {"Key":"Environment","Value":"staging"},{"Key":"AmarisTemporaryRelease","Value":PURPOSE},
                {"Key":"Project","Value":"Amaris"}]
        ebs = {"VolumeSize":30,"VolumeType":"gp3","Encrypted":True,"DeleteOnTermination":True,"Iops":3000,"Throughput":125}
        if volume.get("KmsKeyId"):
            ebs["KmsKeyId"] = volume["KmsKeyId"]
        offers = ec2.describe_instance_type_offerings(LocationType="availability-zone", Filters=[{"Name":"instance-type","Values":[INSTANCE_TYPE]},{"Name":"location","Values":[i["Placement"]["AvailabilityZone"]]}])["InstanceTypeOfferings"]
        assert offers, "Memory-optimized type unavailable in staging AZ"
        request = dict(ImageId=AMI,InstanceType=INSTANCE_TYPE,MinCount=1,MaxCount=1,
            ClientToken=f"{PURPOSE}-{source_id}",IamInstanceProfile={"Arn":PROFILE},
            NetworkInterfaces=[{"DeviceIndex":0,"SubnetId":i["SubnetId"],
              "Groups":[g["GroupId"] for g in i["SecurityGroups"]],
              "AssociatePublicIpAddress":bool(i.get("PublicIpAddress")),"DeleteOnTermination":True}],
            MetadataOptions={"HttpTokens":"required","HttpEndpoint":"enabled","HttpPutResponseHopLimit":1},
            BlockDeviceMappings=[{"DeviceName":i["RootDeviceName"],"Ebs":ebs}],
            TagSpecifications=[{"ResourceType":kind,"Tags":tags} for kind in ("instance","volume")],
            UserData=userdata,InstanceInitiatedShutdownBehavior="stop")
        try:
            ec2.run_instances(**request,DryRun=True)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "DryRunOperation":
                raise
        requests.append(request)
    launched = []
    def registered():
        ids = ecs.list_container_instances(cluster=CLUSTER,status="ACTIVE")["containerInstanceArns"]
        return ecs.describe_container_instances(cluster=CLUSTER,containerInstances=ids)["containerInstances"] if ids else []
    try:
        for request in requests:
            instance = ec2.run_instances(**request)["Instances"][0]["InstanceId"]
            launched.append(instance)
            print("TEMP_HOST_LAUNCHED",instance,flush=True)
        deadline = time.monotonic()+600
        while time.monotonic()<deadline:
            ready=[]
            for host in registered():
                if host["ec2InstanceId"] not in launched or not host["agentConnected"]:
                    continue
                resources={r["name"]:r.get("integerValue",0) for r in host["remainingResources"]}
                if resources.get("MEMORY",0)>=12352 and resources.get("CPU",0)>=416:
                    ready.append({"instance":host["ec2InstanceId"],"memory_mib":resources["MEMORY"],"cpu":resources["CPU"]})
            if len(ready)==2:
                print("CAPACITY_READY:",json.dumps({"temporary_hosts":ready,"total_new_hosts":2,"time_utc":datetime.now(timezone.utc).isoformat()}),flush=True)
                return
            time.sleep(15)
        raise RuntimeError("Replacement hosts did not register with enough memory")
    except Exception:
        # Never terminate an original host or a host that has accepted a workload.
        try:
            hosts={h["ec2InstanceId"]:h for h in registered()}
            for instance in launched:
                h=hosts.get(instance)
                if h:
                    if h["runningTasksCount"] or h["pendingTasksCount"]:
                        print("MANUAL_CLEANUP_REQUIRED",instance,flush=True)
                        continue
                    ecs.update_container_instances_state(cluster=CLUSTER,containerInstances=[h["containerInstanceArn"]],status="DRAINING")
                    refreshed=ecs.describe_container_instances(cluster=CLUSTER,containerInstances=[h["containerInstanceArn"]])["containerInstances"][0]
                    if refreshed["runningTasksCount"] or refreshed["pendingTasksCount"]:
                        print("MANUAL_CLEANUP_REQUIRED",instance,flush=True)
                        continue
                ec2.terminate_instances(InstanceIds=[instance])
                print("FAILED_EXPANSION_HOST_TERMINATED",instance,flush=True)
        except Exception:
            print("MANUAL_CLEANUP_REQUIRED",json.dumps(launched),flush=True)
        raise
if __name__=="__main__":
    main()
