"""Run the exact staging candidate privately on both existing hosts; never serve traffic."""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import ipaddress
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
import boto3
from botocore.config import Config
from identities import django_users,delete_django,airflow_user,delete_airflow
from transport import browser_transport

A,R,C="110156539003","eu-north-1","amaris-ecs-staging"
WEB,AIR,JOBS,RELAY="amaris-web-staging-stateless","amaris-staging-airflow-private","amaris-staging-singleton-jobs","amaris-staging-airflow-private-relay"
FAMILY,REV="amaris-staging-admin-native-monitoring-full-candidate",4
BROWSER_TEST=Path("acceptance/staging_monitor_private_browser.py").resolve()


def client(n):
    return boto3.client(n,region_name=R,config=Config(connect_timeout=5,read_timeout=12,retries={"total_max_attempts":2}))


assert client("sts").get_caller_identity()["Account"]==A
ecs,ec2,ssm,logs=(client(n) for n in ("ecs","ec2","ssm","logs"))
names=[WEB,AIR,JOBS,RELAY]
services={s["serviceName"]:s for s in ecs.describe_services(cluster=C,services=names)["services"]}
for n,r,count in ((WEB,":56",2),(AIR,":2",1),(JOBS,":19",1),(RELAY,":1",1)):
    assert services[n]["taskDefinition"].endswith(r)
    assert (services[n]["desiredCount"],services[n]["runningCount"],services[n]["pendingCount"])==(count,count,0)
web=services[WEB]
network=web["networkConfiguration"]["awsvpcConfiguration"]
check=ecs.describe_task_definition(taskDefinition=f"{FAMILY}:{REV}")["taskDefinition"]
assert check["family"]==FAMILY and check["revision"]==REV and check["status"]=="ACTIVE"
assert sorted(c["name"] for c in check["containerDefinitions"])==["backend","cms","frontend"]
assert {c["name"]:c["memory"] for c in check["containerDefinitions"]}=={"backend":8192,"frontend":4096,"cms":64}
assert all(c["logConfiguration"]["logDriver"]=="awslogs" for c in check["containerDefinitions"])
wanted_env={e["name"]:e["value"] for c in check["containerDefinitions"] if c["name"]=="backend" for e in c["environment"]}
assert wanted_env["AIRFLOW_UI_URL"]=="/airflow/" and wanted_env["AIRFLOW_UI_ENABLED"]=="true"
assert all(wanted_env.get("MONITORING_"+n+"_URL","").startswith("http://") for n in ("GRAFANA","FLOWER","PROMETHEUS"))
assert all(wanted_env.get(k,"false").lower() in ("false","0","", "off") for k in ("AMARIS_COLOCATED_NOTIFICATIONS_ENABLED","COLOCATED_NOTIFICATIONS_ENABLED"))
def tasks(n):
    ids=ecs.list_tasks(cluster=C,serviceName=n,desiredStatus="RUNNING")["taskArns"]
    return ecs.describe_tasks(cluster=C,tasks=ids)["tasks"]
def network_meta(t):
    attach,=[e for e in t["attachments"] if e["type"]=="ElasticNetworkInterface" and e["status"]=="ATTACHED"]
    return {d["name"]:d["value"] for d in attach["details"]}
def host_for(t):
    node,=ecs.describe_container_instances(cluster=C,containerInstances=[t["containerInstanceArn"]])["containerInstances"]
    host,=[i for r in ec2.describe_instances(InstanceIds=[node["ec2InstanceId"]])["Reservations"] for i in r["Instances"]]
    assert host["InstanceType"]=="t4g.xlarge" and host["State"]["Name"]=="running" and node["agentConnected"]
    return node,host
def runtime(t,n):
    rid,=[c["runtimeId"] for c in t["containers"] if c["name"]==n]
    assert re.fullmatch("[a-f0-9]{64}",rid)
    return rid

live=tasks(WEB)
assert len(live)==2 and len({t["containerInstanceArn"] for t in live})==2 and all(t["healthStatus"]=="HEALTHY" for t in live)
placed=[(t,*host_for(t)) for t in live]
placed.sort(key=lambda values:bool(values[2].get("PublicIpAddress")),reverse=True)
assert bool(placed[0][2].get("PublicIpAddress")) and not bool(placed[1][2].get("PublicIpAddress"))
air,=tasks(RELAY)
_,airhost=host_for(air)
airrid=runtime(air,"airflow")
basehost=placed[0][2]["InstanceId"]
baserid=runtime(placed[0][0],"backend")
vpc,={x[2]["VpcId"] for x in placed}
stagegroup,=network["securityGroups"]
stage_sg,=ec2.describe_security_groups(GroupIds=[stagegroup])["SecurityGroups"]
assert stage_sg["VpcId"]==vpc and "stag" in stage_sg["GroupName"].lower() and "prod" not in stage_sg["GroupName"].lower()
token=secrets.token_hex(7)
django_names={role:f"qa_mon_{token}_{role}" for role in ("admin","staff")}
viewer="qa-stg-monitor-"+token
spec=None
peer=None
did_django=did_viewer=False
inflight=set()


def abort(*_):
    raise InterruptedError("Cancelled; run cleanup")


signal.signal(signal.SIGTERM,abort)
signal.signal(signal.SIGINT,abort)


@contextmanager
def link(host,target):
    a=ipaddress.IPv4Address(target)
    assert a.is_private and not a.is_loopback and not a.is_link_local
    assert re.fullmatch(r"i-[0-9a-f]+",host)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0))
        s=probe.getsockname()[1]
    params={"host":[target],"portNumber":["8080"],"localPortNumber":[str(s)]}
    args=["aws","ssm","start-session","--target",host,"--document-name","AWS-StartPortForwardingSessionToRemoteHost",
          "--parameters",json.dumps(params),"--region",R]
    with tempfile.TemporaryFile() as receipt:
        p=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=receipt,stderr=receipt,start_new_session=True)
        try:
            for _ in range(22):
                if p.poll() is not None:raise RuntimeError("SSM private browser tunnel could not be established")
                try:
                    with socket.create_connection(("127.0.0.1",s),timeout=0.4):break
                except OSError:time.sleep(1)
            else:raise TimeoutError("SSM browser tunnel did not start")
            yield s
        finally:
            if p.poll() is None:
                os.killpg(p.pid,signal.SIGTERM)
                try:p.wait(timeout=6)
                except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL)
            receipt.seek(0)
            x=re.search(rb"SessionId:\s*([A-Za-z0-9_.@-]+)",receipt.read(8000))
            if x:
                try:ssm.terminate_session(SessionId=x[1].decode())
                except ssm.exceptions.ClientError:pass


def stop(arn):
    ecs.stop_task(cluster=C,task=arn,reason="End private exact staging browser acceptance")
    for _ in range(22):
        t,=ecs.describe_tasks(cluster=C,tasks=[arn])["tasks"]
        if t["lastStatus"]=="STOPPED":
            inflight.discard(arn)
            return
        time.sleep(2)
    raise TimeoutError("Private shadow did not finish stopping")


try:
    assert BROWSER_TEST.is_file()
    keys=(set(ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members)-{"tags"})
    shadow={k:deepcopy(v) for k,v in check.items() if k in keys}
    exact=deepcopy(shadow)
    shadow["family"]="amaris-staging-private-native-browser-shadow"
    # Only the temporary placement reservation changes; the candidate hard
    # limits, images, routes, permissions, logging and runtime remain exact.
    reserve={"backend":384,"frontend":192,"cms":24}
    for c in shadow["containerDefinitions"]:c["memoryReservation"]=reserve[c["name"]]
    reverted=deepcopy(shadow);reverted["family"]=exact["family"]
    for x,y in zip(reverted["containerDefinitions"],exact["containerDefinitions"]):
        if "memoryReservation" in y:x["memoryReservation"]=y["memoryReservation"]
        else:x.pop("memoryReservation")
    assert reverted==exact
    peer=ec2.create_security_group(GroupName="amaris-staging-private-browser-shadow-"+token,VpcId=vpc,
        Description="Temporary SSM browser access from only the two existing staging host IPs",
        TagSpecifications=[{"ResourceType":"security-group","Tags":[{"Key":"Environment","Value":"staging"},{"Key":"Purpose","Value":"temporary-browser-shadow"}]}])["GroupId"]
    group,=ec2.describe_security_groups(GroupIds=[peer])["SecurityGroups"]
    if group["IpPermissionsEgress"]:ec2.revoke_security_group_egress(GroupId=peer,IpPermissions=group["IpPermissionsEgress"])
    ips=[h["PrivateIpAddress"] for _,_,h in placed]
    assert all(ipaddress.IPv4Address(v).is_private for v in ips)
    ec2.authorize_security_group_ingress(GroupId=peer,IpPermissions=[{
        "IpProtocol":"tcp","FromPort":8080,"ToPort":8080,"IpRanges":[{"CidrIp":v+"/32"} for v in ips]}])
    spec=ecs.register_task_definition(**shadow,tags=[{"key":"Environment","value":"staging"},{"key":"Purpose","value":"no-public-traffic-shadow"}])["taskDefinition"]["taskDefinitionArn"]
    with tempfile.TemporaryDirectory() as d:
        key=Path(d)/"fixture.key"
        subprocess.run(["openssl","genpkey","-algorithm","RSA","-pkeyopt","rsa_keygen_bits:2048","-out",str(key)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        import base64
        pub=base64.b64encode(subprocess.check_output(["openssl","pkey","-in",str(key),"-pubout"],stderr=subprocess.DEVNULL)).decode()
        did_django=True
        pw=django_users(ssm,basehost,baserid,django_names,pub,key)
        did_viewer=True
        airpw=airflow_user(ssm,airhost["InstanceId"],airrid,viewer,pub,key)
        failures=[]
        for number,(src,node,host) in enumerate(placed,1):
            current=None
            try:
                free=next(x["integerValue"] for x in node["remainingResources"] if x["name"]=="MEMORY")
                assert free>=sum(reserve.values())+32
                subnet=network_meta(src)["subnetId"]
                assert subnet in network["subnets"]
                q=ecs.start_task(cluster=C,taskDefinition=spec,containerInstances=[node["containerInstanceArn"]],
                    networkConfiguration={"awsvpcConfiguration":{"assignPublicIp":"DISABLED","subnets":[subnet],"securityGroups":[stagegroup,peer]}},
                    startedBy="staging-private-signed-in-browser-shadow")
                if q["failures"]:
                    f=q["failures"][0]
                    print("SHADOW_PLACEMENT_FAILURE_CLASS",number,f.get("reason","").split(":")[0],flush=True)
                    raise RuntimeError("Private browser shadow could not be placed")
                current,=[t["taskArn"] for t in q["tasks"]]
                inflight.add(current)
                for _ in range(42):
                    v,=ecs.describe_tasks(cluster=C,tasks=[current])["tasks"]
                    if v["lastStatus"]=="RUNNING" and any(a["status"]=="ATTACHED" and a["type"]=="ElasticNetworkInterface" for a in v["attachments"]):break
                    if v["lastStatus"]=="STOPPED":
                        why=" ".join([v.get("stoppedReason","")]+[x.get("reason","") for x in v["containers"]]).lower()
                        print("SHADOW_STARTUP_SAFE_CLASS",number,[s for s in ("ecr","image","resource","secret","log","timeout","permission") if s in why],flush=True)
                        raise RuntimeError("Private browser shadow stopped early")
                    time.sleep(3)
                else:raise TimeoutError("Private browser shadow not running")
                ip=network_meta(v)["privateIPv4Address"]
                origin=("16.171.164.5","51.20.206.175")[number-1]
                with link(host["InstanceId"],ip) as port, browser_transport(origin,port,d) as (proxy,pin):
                    runenv=dict(os.environ,AMARIS_MONITOR_STAGING_BASE="https://"+origin,
                        AMARIS_MONITOR_EXPECTED_TASK_REVISION=f"{FAMILY}:{REV}",AMARIS_SHADOW_BROWSER_CERT_SPKI=pin,
                        AMARIS_SHADOW_BROWSER_PROXY=proxy,AMARIS_MONITOR_ADMIN_USER=django_names["admin"],
                        AMARIS_MONITOR_ADMIN_PASSWORD=pw["admin"],AMARIS_MONITOR_STAFF_USER=django_names["staff"],
                        AMARIS_MONITOR_STAFF_PASSWORD=pw["staff"],AMARIS_MONITOR_AIRFLOW_VIEWER_USER=viewer,
                        AMARIS_MONITOR_AIRFLOW_VIEWER_PASSWORD=airpw)
                    print("SHADOW_HOST_SIGNED_IN_BROWSER_TEST_STARTED",number,flush=True)
                    actual=subprocess.run([sys.executable,str(BROWSER_TEST)],env=runenv,capture_output=True,text=True,timeout=170)
                    for line in actual.stdout.splitlines():
                        if line.startswith(("{","STAGE_BROWSER_GATE_CHECKPOINT")):print(line,flush=True)
                    if actual.returncode:
                        # Only emit the last source line and error class; neither values nor URLs.
                        trail=actual.stderr.splitlines()
                        homes=[(int(m[1]),m[2]) for s in trail if "staging_monitor_private_browser.py" in s and (m:=re.search(r'line ([0-9]+), in ([a-zA-Z_<>]+)',s))]
                        safe=[s.split(":")[0] for s in trail if re.match(r"^(?:AssertionError|TimeoutError|Error|ValueError|RuntimeError):?",s)]
                        print("SHADOW_BROWSER_FAILURE_LOCATION",number,homes[-2:],safe[-2:],flush=True)
                        # Examine only this temporary CMS task's exact stream. No URLs,
                        # account content, cookies or exception details leave the check.
                        stream="web/cms/"+current.rsplit("/",1)[-1]
                        try:
                            source=logs.get_log_events(logGroupName="/ecs/amaris-staging/monitored-apps-v1",
                                logStreamName=stream,startFromHead=False,limit=100)["events"]
                            lines=[row["message"].lower() for row in source]
                            categories=("certificate verify failed","upstream prematurely closed","connect() failed",
                                "upstream timed out","auth request unexpected status","no live upstreams",
                                "ssl_do_handshake() failed","no required ssl certificate was sent"," 502 "," 403 ")
                            print("SHADOW_CMS_SAFE_ERROR_COUNTS",number,{k:sum(k in v for v in lines) for k in categories},flush=True)
                        except logs.exceptions.ResourceNotFoundException:
                            print("SHADOW_CMS_SAFE_ERROR_COUNTS stream-pending",flush=True)
                        raise RuntimeError("Signed-in private staging browser gate did not pass")
                    print("EXACT_CANDIDATE_PRIVATE_SIGNED_IN_GATE_PASSED_ON_EXISTING_HOST",number,flush=True)
                for service_name,group in (("cms","web"),("backend","web"),("frontend","web")):
                    stream=f"{group}/{service_name}/"+current.rsplit("/",1)[-1]
                    for _ in range(12):
                        try:r=logs.get_log_events(logGroupName="/ecs/amaris-staging/monitored-apps-v1",logStreamName=stream,startFromHead=True,limit=5)
                        except logs.exceptions.ResourceNotFoundException:time.sleep(2);continue
                        if r.get("events"):break
                        time.sleep(2)
                    else:raise RuntimeError("Expected exact private stage task stream missing")
                print("CLOUDWATCH_RUNNING_SHADOW_ALL_WEB_CONTAINERS_CONFIRMED",number,flush=True)
            except Exception as exc:
                failures.append(number)
                print("PRIVATE_SHADOW_ACCEPTANCE_SAFE_FAILURE",number,type(exc).__name__,flush=True)
            finally:
                if current and current in inflight:stop(current)
        assert not failures,"Full signed-in gate failed on one or both existing staging hosts"
finally:
    cleanup_errors=[]
    def cleanup(label,fn):
        try:fn()
        except Exception as exc:
            cleanup_errors.append(label)
            print("STAGING_SHADOW_CLEANUP_SAFE_FAILURE",label,type(exc).__name__,flush=True)
    for n in tuple(inflight): cleanup("shadow_task",lambda n=n:stop(n))
    if did_viewer:cleanup("airflow_fixture",lambda:delete_airflow(ssm,airhost["InstanceId"],airrid,viewer))
    if did_django:cleanup("django_fixtures",lambda:delete_django(ssm,basehost,baserid,django_names))
    if spec:cleanup("shadow_definition",lambda:ecs.deregister_task_definition(taskDefinition=spec))
    def remove_peer():
        for attempt in range(18):
            try:ec2.delete_security_group(GroupId=peer);return
            except ec2.exceptions.ClientError as e:
                if e.response["Error"]["Code"]!="DependencyViolation" or attempt==17:raise
                time.sleep(3)
    if peer:cleanup("temporary_peer",remove_peer)
    after={s["serviceName"]:s for s in ecs.describe_services(cluster=C,services=names)["services"]}
    assert all(after[n]["taskDefinition"]==s["taskDefinition"] and after[n]["runningCount"]==s["runningCount"] for n,s in services.items())
    print("LIVE_STAGING_REVISIONS_UNCHANGED_NO_TRAFFIC_SHIFT",flush=True)
    assert not cleanup_errors,"One or more exact staging fixture cleanups need verification"
    print("PRIVATE_STAGING_SHADOWS_AND_ACCEPTANCE_IDENTITIES_CLEANED",flush=True)
