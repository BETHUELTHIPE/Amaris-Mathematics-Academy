"""Place the private Airflow core UI and mTLS relay without touching the scheduler."""
import base64
import ipaddress
import re
import os
from pathlib import Path
import time
import signal
import boto3
from botocore.exceptions import ClientError

A,R,C="110156539003","eu-north-1","amaris-ecs-staging"
WEB,AIR,MON="amaris-web-staging-stateless","amaris-staging-airflow-private","amaris-staging-private-native-monitors-v1"
NAME="amaris-staging-airflow-private-relay"
ROOT="/opt/amaris-staging/airflow-core-relay-v1"
REG=f"{A}.dkr.ecr.{R}.amazonaws.com"

def client(name):return boto3.client(name,region_name=R)

assert client("sts").get_caller_identity()["Account"]==A
ecs,ec2,ssm,ecr=(client(n) for n in ("ecs","ec2","ssm","ecr"))
before={s["serviceName"]:s for s in ecs.describe_services(cluster=C,services=[WEB,AIR,MON])["services"]}
assert before[WEB]["taskDefinition"].endswith(":56") and before[WEB]["runningCount"]==2
assert before[AIR]["taskDefinition"].endswith(":2") and before[AIR]["runningCount"]==1
assert before[MON]["runningCount"]==1
assert not ecs.describe_services(cluster=C,services=[NAME])["services"]
monitor,=ecs.list_tasks(cluster=C,serviceName=MON,desiredStatus="RUNNING")["taskArns"]
record,=ecs.describe_tasks(cluster=C,tasks=[monitor])["tasks"]
node,=ecs.describe_container_instances(cluster=C,containerInstances=[record["containerInstanceArn"]])["containerInstances"]
host,=[i for r in ec2.describe_instances(InstanceIds=[node["ec2InstanceId"]])["Reservations"] for i in r["Instances"]]
assert host["InstanceType"]=="t4g.xlarge" and host.get("PublicIpAddress") and node["agentConnected"]
assert next(v["integerValue"] for v in node["remainingResources"] if v["name"]=="MEMORY")>=1550
private=host["PrivateIpAddress"]
assert ipaddress.IPv4Address(private).is_private
eni,=[n for n in host["NetworkInterfaces"] if n["Attachment"]["DeviceIndex"]==0]
base_groups=[g["GroupId"] for g in eni["Groups"]]
assert len(base_groups)<5
all_groups=ec2.describe_security_groups(Filters=[{"Name":"vpc-id","Values":[host["VpcId"]]}])["SecurityGroups"]
for group in (g for g in all_groups if g["GroupId"] in base_groups):
    assert not any(q["IpProtocol"]=="-1" or (q["IpProtocol"]=="tcp" and any(q["FromPort"]<=p<=q["ToPort"] for p in (8443,8444))) for q in group["IpPermissions"])
websg,=before[WEB]["networkConfiguration"]["awsvpcConfiguration"]["securityGroups"]
airsg,=before[AIR]["networkConfiguration"]["awsvpcConfiguration"]["securityGroups"]
rds,=[g for g in all_groups if any(q["IpProtocol"]=="tcp" and q.get("FromPort")==5432 and q.get("ToPort")==5432 and
    any(s["GroupId"]==airsg for s in q.get("UserIdGroupPairs",[])) for q in g["IpPermissions"])]
assert "prod" not in rds["GroupName"].lower() and "stag" in rds["GroupName"].lower()
airdef=ecs.describe_task_definition(taskDefinition=before[AIR]["taskDefinition"])["taskDefinition"]
air,=airdef["containerDefinitions"]
assert air["name"]=="airflow" and {p["name"] for p in air["secrets"]}=={"AMARIS_AIRFLOW_METADATA","AMARIS_AIRFLOW_RUNTIME"}
digest=os.environ["AMARIS_VERIFIED_RELAY_DIGEST"]
assert re.fullmatch("sha256:[a-f0-9]{64}",digest)
tag=os.environ["AMARIS_VERIFIED_RELAY_TAG"]
assert re.fullmatch("staging-private-airflow-relay-[0-9]+",tag)
info,=ecr.describe_images(repositoryName="amaris-staging-frontend",imageIds=[{"imageDigest":digest}])["imageDetails"]
assert tag in info["imageTags"]
for repo,sha in (("amaris-staging-frontend",digest),(air["image"].split("/",1)[1].split("@")[0],air["image"].split("@")[1])):
    scan=ecr.describe_image_scan_findings(repositoryName=repo,imageId={"imageDigest":sha})
    assert scan["imageScanStatus"]["status"] in ("COMPLETE","ACTIVE")
    v=scan["imageScanFindings"].get("findingSeverityCounts",{})
    assert not v.get("HIGH",0) and not v.get("CRITICAL",0)

def ssm_run(command,timeout=40):
    cid=ssm.send_command(InstanceIds=[host["InstanceId"]],DocumentName="AWS-RunShellScript",TimeoutSeconds=timeout,
         Parameters={"commands":[command],"executionTimeout":[str(timeout-5)]},Comment="Private staging Airflow relay; preserve existing scheduler")["Command"]["CommandId"]
    for _ in range(timeout//2+12):
        try:out=ssm.get_command_invocation(CommandId=cid,InstanceId=host["InstanceId"])
        except ssm.exceptions.InvocationDoesNotExist:time.sleep(2);continue
        if out["Status"] in ("Pending","InProgress","Delayed"):time.sleep(2);continue
        for line in out["StandardOutputContent"].splitlines():
            if line.startswith("AIRFLOW_RELAY_"):print(line)
        if out["Status"]!="Success":
            text=out["StandardErrorContent"].lower()
            print("AIRFLOW_RELAY_HOST_RESULT_CLASS",out["Status"],[s for s in ("permission denied","no such file","address","certificate","connection refused") if s in text])
            raise RuntimeError("Staging isolated support host check failed")
        return
    raise TimeoutError("Staging isolated support host check did not finish")

def abort(*_):raise InterruptedError("Stopping private staging relay provision")
signal.signal(signal.SIGTERM,abort)
signal.signal(signal.SIGINT,abort)
sg=db_rule=web_rule=definition=None
attached=started=False
phase="isolated filesystem preparation"
try:
    raw=base64.b64encode(Path("deploy/aws/airflow-stage/core_ui_only.py").read_bytes()).decode()
    ssm_run(f"""set -eu
    test ! -e {ROOT}
    test -z "$(ss -ltnH | grep -E ':(8443|8444)([[:space:]]|$)' || true)"
    install -d -m 0755 /opt/amaris-staging
    mkdir -m 0755 {ROOT}
    mkdir -m 0755 {ROOT}/src
    mkdir -m 1777 {ROOT}/relay
    printf '%s' '{raw}' | base64 -d > {ROOT}/src/core.py
    chmod 0644 {ROOT}/src/core.py
    echo AIRFLOW_RELAY_ISOLATED_BIND_MOUNTS_READY
    """)
    phase="exact private peers"
    sg=ec2.create_security_group(GroupName="amaris-staging-airflow-private-relay-host-access-v1",Description="Staging-only mTLS Django peer to relay; exact isolated RDS peer",
        VpcId=host["VpcId"],TagSpecifications=[{"ResourceType":"security-group","Tags":[{"Key":"Environment","Value":"staging"},{"Key":"Purpose","Value":"airflow-native-relay"}]}])["GroupId"]
    g,=ec2.describe_security_groups(GroupIds=[sg])["SecurityGroups"]
    if g["IpPermissionsEgress"]:ec2.revoke_security_group_egress(GroupId=sg,IpPermissions=g["IpPermissionsEgress"])
    inbound={"IpProtocol":"tcp","FromPort":8444,"ToPort":8444,"UserIdGroupPairs":[{"GroupId":websg}]}
    outbound={"IpProtocol":"tcp","FromPort":8444,"ToPort":8444,"UserIdGroupPairs":[{"GroupId":sg}]}
    db={"IpProtocol":"tcp","FromPort":5432,"ToPort":5432,"UserIdGroupPairs":[{"GroupId":sg}]}
    ec2.authorize_security_group_ingress(GroupId=sg,IpPermissions=[inbound])
    web_rule,=[r["SecurityGroupRuleId"] for r in ec2.authorize_security_group_egress(GroupId=websg,IpPermissions=[outbound])["SecurityGroupRules"]]
    db_rule,=[r["SecurityGroupRuleId"] for r in ec2.authorize_security_group_ingress(GroupId=rds["GroupId"],IpPermissions=[db])["SecurityGroupRules"]]
    ec2.modify_network_interface_attribute(NetworkInterfaceId=eni["NetworkInterfaceId"],Groups=[*base_groups,sg])
    attached=True
    phase="immutable support revision without scheduler or mail"
    prefix=f"arn:aws:ssm:{R}:{A}:parameter/amaris/staging/airflow/private-ui-mtls/v1/"
    controls=[
        {"name":"airflow","image":air["image"],"entryPoint":["python","-u"],"command":["/test/core.py"],"memory":1280,
         "memoryReservation":1024,"cpu":192,"essential":True,"secrets":air["secrets"],"mountPoints":[
             {"sourceVolume":"src","containerPath":"/test","readOnly":True},
             {"sourceVolume":"relay","containerPath":"/run/amaris-airflow-relay","readOnly":False}]},
        {"name":"relay","image":REG+"/amaris-staging-frontend@"+digest,"memory":160,"cpu":64,"essential":True,
         "environment":[{"name":"AMARIS_AIRFLOW_RELAY_PRIVATE_ADDRESS","value":private}],
         "secrets":[{"name":n,"valueFrom":prefix+p} for n,p in (("AMARIS_AIRFLOW_RELAY_CERT","relay-certificate"),
             ("AMARIS_AIRFLOW_RELAY_KEY","relay-private-key"),("AMARIS_AIRFLOW_GATEWAY_CA","gateway-ca"))],
         "mountPoints":[{"sourceVolume":"relay","containerPath":"/run/amaris-airflow-relay","readOnly":True}]},
    ]
    for c in controls:c["logConfiguration"]={"logDriver":"json-file","options":{"max-size":"3m","max-file":"2"}}
    definition=ecs.register_task_definition(family=NAME,requiresCompatibilities=["EC2"],networkMode="host",
        executionRoleArn=airdef["executionRoleArn"],runtimePlatform={"cpuArchitecture":"ARM64","operatingSystemFamily":"LINUX"},containerDefinitions=controls,
        volumes=[{"name":p,"host":{"sourcePath":ROOT+"/"+p}} for p in ("src","relay")],
        tags=[{"key":"Environment","value":"staging"},{"key":"Purpose","value":"private-airflow-ui-only"}])["taskDefinition"]["taskDefinitionArn"]
    ecs.create_service(cluster=C,serviceName=NAME,taskDefinition=definition,desiredCount=1,launchType="EC2",
        placementConstraints=[{"type":"memberOf","expression":"ec2InstanceId == "+host["InstanceId"]}],
        deploymentConfiguration={"minimumHealthyPercent":0,"maximumPercent":100,"deploymentCircuitBreaker":{"enable":True,"rollback":False}},
        tags=[{"key":"Environment","value":"staging"},{"key":"Purpose","value":"private-airflow-ui-only"}])
    started=True
    phase="verify private mTLS listening and anonymous TLS denial"
    for _ in range(32):
        service,=ecs.describe_services(cluster=C,services=[NAME])["services"]
        if service["runningCount"]==1 and service["pendingCount"]==0:break
        if any(d.get("rolloutState")=="FAILED" for d in service["deployments"]):raise RuntimeError("Private Airflow relay failed startup")
        time.sleep(4)
    else:raise TimeoutError("Private Airflow relay placement timed out")
    relay_ca=ssm.get_parameter(Name="/amaris/staging/airflow/private-ui-mtls/v1/relay-ca")["Parameter"]["Value"]
    # Only the public CA is sent via SSM. No client key/cert in command logs.
    based=base64.b64encode(relay_ca.encode()).decode()
    ssm_run(f"""set -eu
    dst=$(mktemp)
    trap 'rm -f "$dst"' EXIT
    printf '%s' '{based}' | base64 -d > "$dst"
    for _ in $(seq 1 16); do
       if ss -ltnH | grep -Fq '{private}:8444'; then
          status=$(curl -s --max-time 4 --cacert "$dst" --resolve 'airflow-relay.staging.amaris.internal:8444:{private}' \
            -o /dev/null -w '%{{http_code}}' https://airflow-relay.staging.amaris.internal:8444/airflow/ || true)
          if [ "$status" = 400 ] || [ "$status" = 496 ]; then
             echo AIRFLOW_RELAY_PRIVATE_TLS_REACHABLE_AND_UNAUTHENTICATED_CLIENT_DENIED
             exit 0
          fi
       fi
       sleep 3
    done
    exit 1
    """,68)
    after={s["serviceName"]:s for s in ecs.describe_services(cluster=C,services=list(before))["services"]}
    assert all(after[n]["taskDefinition"]==old["taskDefinition"] and after[n]["runningCount"]==old["runningCount"] for n,old in before.items())
    print("AIRFLOW_PRIVATE_RELAY_STAGING_STARTED_NO_SCHEDULER_OR_WEB_ROLLOUT")
except Exception as ex:
    code=ex.response["Error"]["Code"] if isinstance(ex,ClientError) else type(ex).__name__
    print("AIRFLOW_RELAY_PROVISIONING_FAILED",phase,code)
    if started:
        ecs.update_service(cluster=C,service=NAME,desiredCount=0)
        ecs.delete_service(cluster=C,service=NAME,force=True)
    if definition:ecs.deregister_task_definition(taskDefinition=definition)
    if attached:ec2.modify_network_interface_attribute(NetworkInterfaceId=eni["NetworkInterfaceId"],Groups=base_groups)
    if db_rule:ec2.revoke_security_group_ingress(GroupId=rds["GroupId"],SecurityGroupRuleIds=[db_rule])
    if web_rule:ec2.revoke_security_group_egress(GroupId=websg,SecurityGroupRuleIds=[web_rule])
    if sg:ec2.delete_security_group(GroupId=sg)
    raise SystemExit(1) from None
