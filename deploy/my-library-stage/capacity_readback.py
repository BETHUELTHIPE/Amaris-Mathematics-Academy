import json
import boto3
ACCOUNT="110156539003"
REGION="eu-north-1"
CLUSTER="amaris-ecs-staging"
SERVICE="amaris-web-staging-stateless"
assert boto3.client("sts").get_caller_identity()["Account"]==ACCOUNT
ecs=boto3.client("ecs",region_name=REGION)
ec2=boto3.client("ec2",region_name=REGION)
asg=boto3.client("autoscaling",region_name=REGION)
cluster=ecs.describe_clusters(clusters=[CLUSTER])["clusters"][0]
service=ecs.describe_services(cluster=CLUSTER,services=[SERVICE])["services"][0]
assert service["serviceName"]==SERVICE and cluster["clusterName"]==CLUSTER
print("SERVICE:",json.dumps({"revision":service["taskDefinition"].rsplit("/",1)[-1],"desired":service["desiredCount"],"running":service["runningCount"],"pending":service["pendingCount"],"launch_type":service.get("launchType"),"capacity_strategy":service.get("capacityProviderStrategy"),"placement_constraints":service.get("placementConstraints"),"placement_strategy":service.get("placementStrategy"),"network_configuration_present":bool(service.get("networkConfiguration"))}))
names=cluster.get("capacityProviders",[])
print("CAPACITY_PROVIDERS:",json.dumps([{"name":p["name"],"status":p["status"],"autoScalingGroupProvider":p.get("autoScalingGroupProvider")} for p in ecs.describe_capacity_providers(capacityProviders=names)["capacityProviders"] if names] if names else []))
ids=ecs.list_container_instances(cluster=CLUSTER,status="ACTIVE")["containerInstanceArns"]
hosts=ecs.describe_container_instances(cluster=CLUSTER,containerInstances=ids)["containerInstances"]
inst_ids=[h["ec2InstanceId"] for h in hosts]
instances=[i for reservation in ec2.describe_instances(InstanceIds=inst_ids)["Reservations"] for i in reservation["Instances"]]
groups=asg.describe_auto_scaling_instances(InstanceIds=inst_ids)["AutoScalingInstances"]
print("HOSTS:",json.dumps([{"instance":i["InstanceId"],"type":i["InstanceType"],"architecture":i["Architecture"],"availability_zone":i["Placement"]["AvailabilityZone"],"launch_template":i.get("LaunchTemplate"),"asg":next((g["AutoScalingGroupName"] for g in groups if g["InstanceId"]==i["InstanceId"]),None),"remaining":{r["name"]:r.get("integerValue") for r in next(h for h in hosts if h["ec2InstanceId"]==i["InstanceId"])["remainingResources"] if r["name"] in ("MEMORY","CPU")}} for i in instances]))
group_names=sorted({g["AutoScalingGroupName"] for g in groups})
if group_names:
    for g in asg.describe_auto_scaling_groups(AutoScalingGroupNames=group_names)["AutoScalingGroups"]:
        print("GROUP:",json.dumps({k:g.get(k) for k in ["AutoScalingGroupName","MinSize","MaxSize","DesiredCapacity","LaunchTemplate","MixedInstancesPolicy","AvailabilityZones","VPCZoneIdentifier","CapacityRebalance","NewInstancesProtectedFromScaleIn","SuspendedProcesses"]},default=str))
        print("GROUP_TAGS:",json.dumps([{"key":t["Key"],"value":t["Value"]} for t in g.get("Tags",[]) if t["Key"].lower() in ("name","environment","project","amazonecsmanaged","aws:cloudformation:stack-name")]))
        print("GROUP_MEMBERS:",json.dumps([{k:i.get(k) for k in ("InstanceId","InstanceType","LifecycleState","HealthStatus","ProtectedFromScaleIn")} for i in g["Instances"]]))
print("READ_ONLY_COMPLETE")
