"""Install the prepared native monitor sidecars on one approved ECS host only."""
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlencode
import base64
import ipaddress
import json
import re
import signal
import time
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

A,R,C="110156539003","eu-north-1","amaris-ecs-staging"
WEB="amaris-web-staging-stateless"
NAME="amaris-staging-private-native-monitors-v2"
FAMILY="amaris-staging-private-native-monitors"
REG=f"{A}.dkr.ecr.{R}.amazonaws.com/amaris-staging-frontend"
DIG={"grafana":"fe49dbf1c45a7156fa4565babfee918087752563e57f99acb3739ef6d75a7186",
     "prometheus":"21319429c4cea4f7595894236bccaeb659f07a1428b07290a8ee7a2ccc64da5a",
     "adapter":"46b695fbaaa1675cb01fd33f82a8e07202fd06221446ad346931743de6a603d3"}
PORTS=(3000,5555,9090)
ROOT="/opt/amaris-staging/native-monitors-v6"
MOUNT="/amaris-monitor"
HOST_ROUTE_PROOF=False


def client(name):
    return boto3.client(name,region_name=R,config=Config(connect_timeout=5,read_timeout=12))


assert client("sts").get_caller_identity()["Account"]==A
ecs,ec2,iam,ssm,ecr=(client(n) for n in ("ecs","ec2","iam","ssm","ecr"))
original={row["serviceName"]:row for row in ecs.describe_services(cluster=C,services=[WEB,"amaris-staging-airflow-private","amaris-staging-singleton-jobs"])["services"]}
w=original[WEB]
assert w["taskDefinition"].endswith(":56") and (w["desiredCount"],w["runningCount"],w["pendingCount"])==(2,2,0)
assert original["amaris-staging-singleton-jobs"]["taskDefinition"].endswith(":19")
assert original["amaris-staging-airflow-private"]["taskDefinition"].endswith(":2")
old=ecs.describe_services(cluster=C,services=["amaris-staging-private-native-monitors","amaris-staging-private-native-monitors-v1"])["services"]
assert all(x["status"] in ("INACTIVE","DRAINING") and not x["runningCount"] and not x["pendingCount"] and not x["desiredCount"] for x in old),"Wait for the previous rolled-back task to disappear"
assert all(x["status"]=="INACTIVE" for x in ecs.describe_services(cluster=C,services=[NAME])["services"]),"Do not overwrite a pre-existing support service"
web_group,=w["networkConfiguration"]["awsvpcConfiguration"]["securityGroups"]
wsg,=ec2.describe_security_groups(GroupIds=[web_group])["SecurityGroups"]
vpc=wsg["VpcId"]
assert "stag" in wsg["GroupName"].lower() and "prod" not in wsg["GroupName"].lower()
subnets=ec2.describe_subnets(SubnetIds=w["networkConfiguration"]["awsvpcConfiguration"]["subnets"])["Subnets"]
assert all(n["VpcId"]==vpc and ipaddress.IPv4Network(n["CidrBlock"]).is_private for n in subnets)
task=ecs.describe_task_definition(taskDefinition=w["taskDefinition"])["taskDefinition"]
executionrole=task["executionRoleArn"]
assert "stag" in executionrole.lower() and "prod" not in executionrole.lower()
adapter_role=iam.get_role(RoleName="amaris-staging-monitor-discovery")["Role"]["Arn"]
assert adapter_role==f"arn:aws:iam::{A}:role/amaris-staging-monitor-discovery"
backend,=[c for c in task["containerDefinitions"] if c["name"]=="backend"]
assert backend["image"]==REG+"@sha256:"+DIG["adapter"]
params={r["name"]:r["valueFrom"] for r in backend["secrets"]}
ref=params["MONITORING_FLOWER_BASIC_AUTH"]
assert "stag" in ref.lower() and "prod" not in ref.lower()
for key,d in DIG.items():
    scan=ecr.describe_image_scan_findings(repositoryName="amaris-staging-frontend",imageId={"imageDigest":"sha256:"+d})
    finding=scan["imageScanFindings"].get("findingSeverityCounts",{})
    assert scan["imageScanStatus"]["status"]=="COMPLETE" and all(finding.get(k,0)==0 for k in ("HIGH","CRITICAL")),key
broker,=ec2.describe_security_groups(Filters=[
    {"Name":"group-name","Values":["amaris-staging-private-valkey-candidate"]},{"Name":"vpc-id","Values":[vpc]},
])["SecurityGroups"]
assert any(x.get("FromPort")==6379 and x.get("ToPort")==6379 for x in broker["IpPermissions"])
cis=ecs.list_container_instances(cluster=C,status="ACTIVE")["containerInstanceArns"]
nodes=ecs.describe_container_instances(cluster=C,containerInstances=cis)["containerInstances"]
inventory=ec2.describe_instances(InstanceIds=[n["ec2InstanceId"] for n in nodes if n["agentConnected"]])["Reservations"]
host,=[i for r in inventory for i in r["Instances"] if i["InstanceType"]=="t4g.xlarge" and i.get("PublicIpAddress") and i["State"]["Name"]=="running"]
node,=[n for n in nodes if n["ec2InstanceId"]==host["InstanceId"]]
assert host["VpcId"]==vpc
assert next(a["integerValue"] for a in node["remainingResources"] if a["name"]=="MEMORY")>=2400
assert any("task-iam-role-network-host" in a["name"] for a in node["attributes"])
private=host["PrivateIpAddress"]
assert ipaddress.IPv4Address(private).is_private
eni,=[i for i in host["NetworkInterfaces"] if i.get("Attachment",{}).get("DeviceIndex")==0]
groups=[x["GroupId"] for x in eni["Groups"]]
assert len(groups)<5
rules=ec2.describe_security_groups(GroupIds=groups)["SecurityGroups"]
assert not any(p["IpProtocol"]=="-1" or (p["IpProtocol"]=="tcp" and any(p["FromPort"]<=v<=p["ToPort"] for v in PORTS+(8877,))) for g in rules for p in g["IpPermissions"])
created_sg=None
broker_ingress=None
web_egress=[]
metrics_ingress=None
eni_changed=False
definition=None
service_started=False
files_owned=False


def invoke(body, seconds=30):
    i=host["InstanceId"]
    r=ssm.send_command(InstanceIds=[i],DocumentName="AWS-RunShellScript",TimeoutSeconds=seconds+5,
        Parameters={"commands":[body],"executionTimeout":[str(seconds)]},
        Comment="Private staging native monitor support; no app or scheduler rollout")["Command"]["CommandId"]
    for _ in range(seconds//2+7):
        try:v=ssm.get_command_invocation(CommandId=r,InstanceId=i)
        except ssm.exceptions.InvocationDoesNotExist:time.sleep(2);continue
        if v["Status"] in ("Pending","InProgress","Delayed"):time.sleep(2);continue
        for line in v["StandardOutputContent"].splitlines():
            if line.startswith("AMARIS_MONITOR_SUPPORT_"):print(line)
        if v["Status"]!="Success":
            raw=v.get("StandardErrorContent","").lower()
            print("PRIVATE_HOST_COMMAND_ERROR_CATEGORIES",[x for x in ("permission denied","no such file","not found","address in use","invalid","timed out") if x in raw])
            raise AssertionError("Host monitor command did not pass")
        return
    raise TimeoutError("Private monitor support command timeout")


def stop(*_):
    raise InterruptedError("cancelled")


signal.signal(signal.SIGINT,stop)
signal.signal(signal.SIGTERM,stop)
phase="prepare isolated host bind mounts"
try:
    assembly=Path("deploy/aws/monitoring-stage")
    flower=(assembly/"flower_staging_observer.py").read_text()
    discovery=(assembly/"ecs_metrics_discovery.py").read_text()
    prom="""global:
  scrape_interval: 15s
  scrape_timeout: 6s
scrape_configs:
  - job_name: amaris-staging-django
    file_sd_configs:
      - files: ["/amaris-monitor/runtime/staging-django-targets.json"]
        refresh_interval: 5s
"""
    ds=f"""apiVersion: 1
datasources:
  - name: Amaris Staging Prometheus
    type: prometheus
    uid: amaris-prometheus
    url: http://{private}:9090/admin/monitoring/prometheus/
    access: proxy
    isDefault: true
    editable: false
"""
    prov="""apiVersion: 1
providers:
  - name: Staging
    disableDeletion: true
    allowUiUpdates: false
    options: {path: /amaris-monitor/config/dashboards}
"""
    dashboard={"title":"Staging Django scrape health","uid":"amaris-stage-fresh","schemaVersion":41,"version":1,"editable":False,"panels":[{"id":1,"title":"Live Django replicas","type":"timeseries","gridPos":{"x":0,"y":0,"w":24,"h":10},"datasource":{"type":"prometheus","uid":"amaris-prometheus"},"targets":[{"refId":"A","expr":"up{environment=\"staging\",service=\"amaris-web-staging-stateless\"}","legendFormat":"{{replica}}"}]}]}
    files={"config/flower.py":flower,"config/discovery.py":discovery,"config/prometheus.yml":prom,
           "config/provision/datasources/prometheus.yml":ds,"config/provision/dashboards/amaris.yml":prov,
           "config/dashboards/native-staging.json":json.dumps(dashboard)}
    sh=f"""set -eu
    umask 022
    echo AMARIS_MONITOR_SUPPORT_BOOTSTRAP_BEGIN
    test ! -e {ROOT}
    echo AMARIS_MONITOR_SUPPORT_BOOTSTRAP_PATH_NEW
    test "$(awk '/MemAvailable:/ {{print $2}}' /proc/meminfo)" -ge 6000000
    echo AMARIS_MONITOR_SUPPORT_BOOTSTRAP_MEMORY_OK
    test -z "$(ss -ltnH | grep -E ':(3000|5555|9090|8877)([[:space:]]|$)' || true)"
    echo AMARIS_MONITOR_SUPPORT_BOOTSTRAP_PORTS_CLEAR
    test ! -L /opt/amaris-staging
    install -d -m 0755 /opt/amaris-staging
    mkdir -m 0755 {ROOT}
    touch {ROOT}/AMARIS_STAGING_MONITOR_PROVISIONING_V1
    mkdir -p {ROOT}/config/provision/datasources {ROOT}/config/provision/dashboards {ROOT}/config/dashboards {ROOT}/runtime {ROOT}/data/grafana {ROOT}/data/prometheus
    chown 10001:10001 {ROOT}/runtime
    chmod 0755 {ROOT}/runtime
    chown 472:472 {ROOT}/data/grafana
    chown 65534:65534 {ROOT}/data/prometheus
    chmod 0750 {ROOT}/data/grafana {ROOT}/data/prometheus
    echo AMARIS_MONITOR_SUPPORT_BOOTSTRAP_LAYOUT_READY
    """
    for path,data in files.items():
        sh+=f"\nprintf %s '{base64.b64encode(data.encode()).decode()}' | base64 -d >{ROOT}/{path}\n"
    files_owned=True
    invoke(sh)
    phase="dedicated peer security group"
    created_sg=ec2.create_security_group(GroupName="amaris-staging-native-monitor-host-access-v1",VpcId=vpc,
        Description="Exact staging Django-to-native-monitor ports on existing approved host",
        TagSpecifications=[{"ResourceType":"security-group","Tags":[{"Key":"Environment","Value":"staging"},{"Key":"Purpose","Value":"protected-native-monitors"}]}])["GroupId"]
    sg=ec2.describe_security_groups(GroupIds=[created_sg])["SecurityGroups"][0]
    if sg["IpPermissionsEgress"]:ec2.revoke_security_group_egress(GroupId=created_sg,IpPermissions=sg["IpPermissionsEgress"])
    inbound=[{"IpProtocol":"tcp","FromPort":port,"ToPort":port,"UserIdGroupPairs":[{"GroupId":web_group}]} for port in PORTS]
    ec2.authorize_security_group_ingress(GroupId=created_sg,IpPermissions=inbound)
    phase="authorize exact Django-to-monitor peer egress"
    # Staging web uses a deny-by-default egress group. Permit only these three
    # TCP ports to this one tagged monitor peer, not the whole subnet/Internet.
    existing_egress=[{"IpProtocol":"tcp","FromPort":port,"ToPort":port,
        "UserIdGroupPairs":[{"GroupId":created_sg,"Description":"Amaris Django Admin private native monitor"}]}
        for port in PORTS]
    reply=ec2.authorize_security_group_egress(GroupId=web_group,IpPermissions=existing_egress)
    web_egress=[rule["SecurityGroupRuleId"] for rule in reply["SecurityGroupRules"]]
    assert len(web_egress)==len(PORTS) and set(PORTS)=={r["FromPort"] for r in reply["SecurityGroupRules"]}
    print("EXACT_STAGING_DJANGO_TO_NATIVE_MONITOR_EGRESS_CONFIGURED_ONLY")
    phase="authorize exact receiver for Django metrics only"
    metrics=ec2.authorize_security_group_ingress(GroupId=web_group,IpPermissions=[{
        "IpProtocol":"tcp","FromPort":8000,"ToPort":8000,
        "UserIdGroupPairs":[{"GroupId":created_sg,"Description":"Exact staging native monitor metrics adapter only"}],
    }])
    metrics_ingress,=[r["SecurityGroupRuleId"] for r in metrics["SecurityGroupRules"]]
    print("EXACT_STAGING_NATIVE_METRICS_INGRESS_CONFIGURED_ONLY")
    phase="authorize exact existing DB14 broker source"
    broker_ingress=ec2.authorize_security_group_ingress(GroupId=broker["GroupId"],IpPermissions=[{
        "IpProtocol":"tcp","FromPort":6379,"ToPort":6379,"UserIdGroupPairs":[{"GroupId":created_sg,"Description":"Staging native Flower observer only"}],
    }])["SecurityGroupRules"][0]["SecurityGroupRuleId"]
    phase="attach exact staging-only peer group"
    ec2.modify_network_interface_attribute(NetworkInterfaceId=eni["NetworkInterfaceId"],Groups=[*groups,created_sg])
    eni_changed=True
    def component(name,dig,entry,cmd,env,ram,mount,secret=None):
        opts={"name":name,"image":REG+"@sha256:"+DIG[dig],"entryPoint":entry,"command":cmd,"memory":ram,"cpu":96,"essential":True,
            "environment":[{"name":k,"value":v} for k,v in env.items()],"mountPoints":mount,
            "logConfiguration":{"logDriver":"json-file","options":{"max-size":"5m","max-file":"2"}}}
        if name=="discovery":opts["user"]="10001:10001"
        if secret:opts["secrets"]=secret
        return opts
    def m(source,path,readonly=True):
        return {"sourceVolume":source,"containerPath":MOUNT+"/"+path,"readOnly":readonly}
    config=m("config","config")
    ca_ref=f"arn:aws:ssm:{R}:{A}:parameter/amaris/staging/valkey-recovery/v1"
    components=[
        component("grafana","grafana",["/usr/share/grafana/bin/grafana"],["server","--homepath","/usr/share/grafana"],{
            "GF_SERVER_HTTP_ADDR":private,"GF_SERVER_ROOT_URL":"https://16.171.164.5/admin/monitoring/grafana/","GF_SERVER_SERVE_FROM_SUB_PATH":"true",
            "GF_AUTH_ANONYMOUS_ENABLED":"true","GF_AUTH_ANONYMOUS_ORG_ROLE":"Viewer","GF_AUTH_DISABLE_LOGIN_FORM":"true",
            "GF_ANALYTICS_REPORTING_ENABLED":"false","GF_PLUGINS_PREINSTALL_DISABLED":"true",
            "GF_PATHS_PROVISIONING":MOUNT+"/config/provision","GF_PATHS_DATA":MOUNT+"/data/grafana",
        },512,[config,m("grafana","data/grafana",False)]),
        component("prometheus","prometheus",["/bin/prometheus"],["--config.file="+MOUNT+"/config/prometheus.yml","--storage.tsdb.path="+MOUNT+"/data/prometheus",
            "--web.listen-address="+private+":9090","--web.route-prefix=/admin/monitoring/prometheus","--web.external-url=https://16.171.164.5/admin/monitoring/prometheus/",
            "--storage.tsdb.retention.time=14d","--storage.tsdb.retention.size=2GB"],{},224,[config,m("prometheus","data/prometheus",False),m("runtime","runtime")]),
        component("discovery","adapter",["python"],["-u",MOUNT+"/config/discovery.py"],{
            "AMARIS_STAGING_TARGET_SUBNETS":",".join(sorted(n["CidrBlock"] for n in subnets)),
            "AMARIS_STAGING_DJANGO_HOST":"16.171.164.5","AMARIS_PROMETHEUS_DISCOVERY_FILE":MOUNT+"/runtime/staging-django-targets.json",
            "AWS_EC2_METADATA_DISABLED":"true",
        },128,[config,m("runtime","runtime",False)]),
        component("flower","adapter",["python"],["-u",MOUNT+"/config/flower.py"],{"AMARIS_FLOWER_BIND":private,
            "AWS_EC2_METADATA_DISABLED":"true"},224,[config],[{"name":"CELERY_BROKER_URL","valueFrom":ca_ref+"/celery-broker-fresh-url"},
            {"name":"FLOWER_BASIC_AUTH","valueFrom":ref},{"name":"AMARIS_SHARED_VALKEY_CA","valueFrom":ca_ref+"/trusted-ca"}]),
    ]
    phase="register exact support task definition"
    definition=ecs.register_task_definition(family=FAMILY,requiresCompatibilities=["EC2"],networkMode="host",
        executionRoleArn=executionrole,taskRoleArn=adapter_role,runtimePlatform={"cpuArchitecture":"ARM64","operatingSystemFamily":"LINUX"},
        containerDefinitions=components,volumes=[{"name":name,"host":{"sourcePath":ROOT+"/"+src}} for name,src in (
            ("config","config"),("runtime","runtime"),("grafana","data/grafana"),("prometheus","data/prometheus"))],
        tags=[{"key":"Environment","value":"staging"},{"key":"Purpose","value":"protected-native-monitors"}])["taskDefinition"]["taskDefinitionArn"]
    phase="place support task on approved existing host"
    action=ecs.create_service(cluster=C,serviceName=NAME,taskDefinition=definition,desiredCount=1,launchType="EC2",
        placementConstraints=[{"type":"memberOf","expression":"ec2InstanceId == "+host["InstanceId"]}],
        deploymentConfiguration={"minimumHealthyPercent":0,"maximumPercent":100,"deploymentCircuitBreaker":{"enable":True,"rollback":False}},
        tags=[{"key":"Environment","value":"staging"},{"key":"Purpose","value":"protected-native-monitors"}])
    service_started=True
    for _ in range(38):
        result,=ecs.describe_services(cluster=C,services=[NAME])["services"]
        if result["runningCount"]==1 and result["pendingCount"]==0:break
        if any(d.get("rolloutState")=="FAILED" for d in result["deployments"]):raise RuntimeError("Private support task failed to start")
        time.sleep(4)
    else:raise TimeoutError("Private support service did not start")
    phase="verify local native monitor tool health"
    test=f"""set -eu
    for _ in $(seq 1 20); do
      if curl -fsS --max-time 4 http://{private}:3000/admin/monitoring/grafana/api/health >/dev/null &&
         curl -fsS --max-time 4 http://{private}:9090/admin/monitoring/prometheus/-/ready >/dev/null &&
         test "$(curl -sS --max-time 3 -o /dev/null -w '%{{http_code}}' http://{private}:5555/admin/monitoring/flower/)" = 401 &&
         python3 -c 'import json; assert len(json.load(open("{ROOT}/runtime/staging-django-targets.json")))==2'; then
           echo AMARIS_MONITOR_SUPPORT_LOCAL_GRAFANA_PROMETHEUS_AND_AUTHENTICATED_FLOWER_READY
           exit 0
      fi
      sleep 3
    done
    exit 1
    """
    invoke(test,85)
    phase="verify restricted connectivity from both staging replicas"
    for entry in ecs.describe_tasks(cluster=C,tasks=ecs.list_tasks(cluster=C,serviceName=WEB,desiredStatus="RUNNING")["taskArns"])["tasks"]:
        rid,=[c["runtimeId"] for c in entry["containers"] if c["name"]=="backend"]
        assert re.fullmatch(r"[a-f0-9]{64}",rid)
        web_node,=[r for r in nodes if r["containerInstanceArn"]==entry["containerInstanceArn"]]
        code=r"""
import base64,json,os,time
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
host="__HOST__"
key=b"MONITORING_FLOWER_BASIC_AUTH="
runtime=[piece[len(key):].decode() for piece in Path("/proc/1/environ").read_bytes().split(b"\x00") if piece.startswith(key)]
a=(runtime[0] if runtime else os.environ.get("MONITORING_FLOWER_BASIC_AUTH"))
if not a or ":" not in a:
    print("PRIVATE_SUPPORT_PROBE_STATES flower-runtime-auth-not-loaded")
    raise SystemExit(1)
auth={"Authorization":"Basic "+base64.b64encode(a.encode()).decode()}
def query(url,headers=None):
    with urlopen(Request(url,headers=headers or {}),timeout=3) as response:
        assert response.status==200
        return json.load(response)
checks=(
    ("grafana",f"http://{host}:3000/admin/monitoring/grafana/api/health",{},
      lambda g:("ready",) if g.get("database")=="ok" else ("bad-database",)),
    ("prometheus",f"http://{host}:9090/admin/monitoring/prometheus/api/v1/targets",{},
      lambda j:tuple(sorted(x.get("health","unknown") for x in j["data"]["activeTargets"]))),
    ("flower",f"http://{host}:5555/admin/monitoring/flower/api/workers?status=true",auth,
      lambda p:("worker-ready",) if any(v is True for v in p.values()) else ("worker-not-visible",)),
)
wanted={"grafana":("ready",),"prometheus":("up","up"),"flower":("worker-ready",)}
last=None
end=time.monotonic()+65
while time.monotonic()<end:
    states={}
    for tool,path,headers,result in checks:
        try:
            states[tool]=result(query(path,headers))
        except HTTPError as e:
            states[tool]=(f"http-{e.code}",)
        except (OSError,ValueError,KeyError,AssertionError) as e:
            states[tool]=(type(e).__name__,)
    if states!=last:
        print("PRIVATE_SUPPORT_PROBE_STATES",json.dumps(states,sort_keys=True),flush=True)
        last=states
    if states==wanted:
        print("STAGING_SUPPORT_ONE_DJANGO_REPLICA_SAW_REAL_TARGETS_AND_ACTIVE_WORKER",flush=True)
        break
    time.sleep(3)
else:raise SystemExit(1)
""".replace("__HOST__",private)
        payload=f"docker exec -i {rid} python -u - <<'CHECK'\n"+code+"\nCHECK"
        iid=web_node["ec2InstanceId"]
        command=ssm.send_command(InstanceIds=[iid],DocumentName="AWS-RunShellScript",TimeoutSeconds=100,
            Parameters={"commands":[payload],"executionTimeout":["95"]},Comment="Verify the new native monitors over the restricted private link from current Django")["Command"]["CommandId"]
        for _ in range(50):
            try: v=ssm.get_command_invocation(CommandId=command,InstanceId=iid)
            except ssm.exceptions.InvocationDoesNotExist:time.sleep(2);continue
            if v["Status"] in ("Pending","InProgress","Delayed"):time.sleep(2);continue
            for event in v["StandardOutputContent"].splitlines():
                if event.startswith("PRIVATE_SUPPORT_PROBE_STATES "):print(event)
            assert v["Status"]=="Success" and "STAGING_SUPPORT_ONE_DJANGO_REPLICA_SAW_REAL_TARGETS_AND_ACTIVE_WORKER" in v["StandardOutputContent"]
            print("ONE_OF_TWO_CURRENT_STAGING_DJANGO_REPLICAS_VERIFIED_INTERNAL_MONITOR_CONNECTIVITY_AND_FRESH_DATA")
            break
        else:raise TimeoutError("Current Django replica diagnostics timed out")
    fresh={s["serviceName"]:s for s in ecs.describe_services(cluster=C,services=list(original))["services"]}
    assert all(fresh[n]["taskDefinition"]==old["taskDefinition"] and fresh[n]["runningCount"]==old["runningCount"] for n,old in original.items())
    print("PRIVATE_STAGING_MONITOR_SUPPORT_INSTALLED_ON_EXISTING_HOST_NO_WEB_ROLLOUT")
except Exception as error:
    status=error.response["Error"]["Code"] if isinstance(error,ClientError) else type(error).__name__
    print("PROVISIONING_STAGE_MONITOR_FAILURE",phase,status)
    if service_started:
        ecs.update_service(cluster=C,service=NAME,desiredCount=0)
        ecs.delete_service(cluster=C,service=NAME,force=True)
    if definition:ecs.deregister_task_definition(taskDefinition=definition)
    if eni_changed:ec2.modify_network_interface_attribute(NetworkInterfaceId=eni["NetworkInterfaceId"],Groups=groups)
    if broker_ingress:ec2.revoke_security_group_ingress(GroupId=broker["GroupId"],SecurityGroupRuleIds=[broker_ingress])
    if metrics_ingress:ec2.revoke_security_group_ingress(GroupId=web_group,SecurityGroupRuleIds=[metrics_ingress])
    if web_egress:ec2.revoke_security_group_egress(GroupId=web_group,SecurityGroupRuleIds=web_egress)
    if created_sg:ec2.delete_security_group(GroupId=created_sg)
    # Retain candidate files if a task may have started; it is not referenced
    # after rollback and does not replace the preserved monitor archive.
    if files_owned:print("STAGING_CANDIDATE_FILES_MAY_REMAIN_NOT_REFERENCED_AFTER_NETWORK_ROLLBACK")
    raise SystemExit(1) from None
