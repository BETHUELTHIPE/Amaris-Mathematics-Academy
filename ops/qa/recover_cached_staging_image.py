"""Stage-only rollback archive recovery. Never changes any ECS service or host permissions."""
import contextlib
import json
import os
import re
import secrets
import shlex
import socket
import subprocess
import tempfile
import time
import urllib.request

import boto3

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
REPO = "amaris-staging-frontend"
REGISTRY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
POLICY = {
    "amaris-web-staging-stateless": ("amaris-ecs-staging-alb-web:44", "backend"),
    "amaris-staging-singleton-jobs": ("amaris-ecs-staging-singleton-jobs:15", "celery-worker"),
}
DIGESTS = {"backend": "sha256:1e0784e76c3414081278edb11b15a769a41f10851846ac626326eecf211640a1",
           "celery-worker": "sha256:8a02f416195ae50d96380deb61ce96ea048b71cf08a7fc305baa32147ecdf4a6"}
assert boto3.client("sts").get_caller_identity()["Account"] == ACCOUNT
ecs, ecr, ssm = [boto3.client(service,region_name=REGION) for service in ("ecs","ecr","ssm")]
run = os.environ["GITHUB_RUN_ID"]
assert run.isdecimal()

REMOTE = """
import hmac, http.server, json, socketserver, subprocess, time, zlib
ref, port, token = ARGS
info = json.loads(subprocess.check_output(["docker","image","inspect",ref], text=True))[0]
assert info["Architecture"]=="arm64" and 0 < info["Size"] <= 900000000
print(json.dumps({"id":info["Id"],"rootfs":info["RootFS"]["Layers"]}),flush=True)
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        if not hmac.compare_digest(self.path,"/"+token):
            self.send_error(404); return
        with subprocess.Popen(["nice","-n","19","docker","image","save",info["Id"]],
                              stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
            self.send_response(200)
            self.send_header("Content-Type","application/gzip")
            self.send_header("Transfer-Encoding","chunked")
            self.end_headers()
            try:
                compressor=zlib.compressobj(1,zlib.DEFLATED,31)
                def emit(chunk):
                    if chunk:
                        self.wfile.write((format(len(chunk),"x")+"\\r\\n").encode()+chunk+b"\\r\\n")
                while chunk := proc.stdout.read(256*1024):
                    emit(compressor.compress(chunk))
                if proc.wait():
                    raise RuntimeError("docker save by confirmed config ID failed")
                emit(compressor.flush())
                self.wfile.write(b"0\\r\\n\\r\\n")
                self.server.done=True
            finally:
                if proc.poll() is None:
                    proc.terminate()
class Local(socketserver.TCPServer):
    timeout=3
    done=False
with Local(("127.0.0.1",port),Handler) as server:
    deadline=time.monotonic()+350
    while not server.done and time.monotonic()<deadline:
        server.handle_request()
    assert server.done
"""


def locate(service, revision, component):
    row = ecs.describe_services(cluster=CLUSTER,services=[service])["services"][0]
    assert row["status"]=="ACTIVE" and row["taskDefinition"].endswith("/"+revision)
    expected = 2 if component=="backend" else 1
    assert row["runningCount"]==row["desiredCount"]==expected and row["pendingCount"]==0
    ids = ecs.list_tasks(cluster=CLUSTER,serviceName=service,desiredStatus="RUNNING")["taskArns"]
    tasks = ecs.describe_tasks(cluster=CLUSTER,tasks=ids)["tasks"]
    assert len(tasks)==expected
    for task in tasks:
        assert task["taskDefinitionArn"]==row["taskDefinition"] and task["lastStatus"]=="RUNNING"
        c, = [c for c in task["containers"] if c["name"]==component]
        assert c["imageDigest"]==DIGESTS[component]
    host = ecs.describe_container_instances(cluster=CLUSTER,containerInstances=[tasks[0]["containerInstanceArn"]])["containerInstances"][0]
    assert host["agentConnected"] and re.fullmatch(r"i-[0-9a-f]+",host["ec2InstanceId"])
    return host["ec2InstanceId"]


def manifest(value):
    obj=ecr.batch_get_image(repositoryName=REPO,imageIds=[value])
    if obj.get("images"):
        return obj["images"][0]
    assert all(f["failureCode"]=="ImageNotFound" for f in obj.get("failures",[]))
    return None


def recover(host, component):
    original=DIGESTS[component]
    if manifest({"imageDigest":original}):
        print("REGISTRY_ORIGINAL_ALREADY_PRESENT",component,flush=True)
        return
    ref=f"{REGISTRY}/{REPO}@{original}"
    port=20000+secrets.randbelow(30000)
    token=secrets.token_hex(32)
    program=REMOTE.replace("ARGS",repr((ref,port,token)),1)
    import botocore.exceptions
    params={"Target":host,"DocumentName":"AWS-StartPortForwardingSession",
            "Parameters":{"portNumber":[str(port)],"localPortNumber":[str(port)]}}
    session=ssm.start_session(**params)
    process=None
    cmd=None
    try:
        process=subprocess.Popen(["session-manager-plugin",json.dumps(session),REGION,"StartSession","",
            json.dumps(params),f"https://ssm.{REGION}.amazonaws.com"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for n in range(20):
            if process.poll() is not None:
                raise RuntimeError("authenticated tunnel did not start")
            try:
                with socket.create_connection(("127.0.0.1",port),timeout=1): break
            except OSError: time.sleep(1)
        else: raise RuntimeError("authenticated tunnel did not bind")
        cmd=ssm.send_command(InstanceIds=[host],DocumentName="AWS-RunShellScript",
            Comment="Recover immutable staging image only; no running filesystem or database",
            Parameters={"commands":["python3 -c "+shlex.quote(program)],"executionTimeout":["390"]},TimeoutSeconds=420)["Command"]["CommandId"]
        with tempfile.TemporaryDirectory() as folder:
            archive=os.path.join(folder,"staging-image.tar.gz")
            opened=None
            for n in range(30):
                try:
                    opened=urllib.request.urlopen(f"http://127.0.0.1:{port}/{token}",timeout=90)
                    break
                except OSError:
                    time.sleep(2)
            if opened is None: raise RuntimeError("local image stream did not become available")
            size=0
            try:
                with opened as response, open(archive,"wb") as output:
                    while chunk := response.read(1024*1024):
                        size+=len(chunk)
                        assert size<=1100000000
                        output.write(chunk)
                assert size>1000000
            except Exception as exc:
                print("ARCHIVE_TRANSFER_STOPPED",component,type(exc).__name__,size,flush=True)
                try:
                    status=ssm.get_command_invocation(CommandId=cmd,InstanceId=host)["Status"]
                    print("REMOTE_ARCHIVE_STATUS",status,flush=True)
                except ssm.exceptions.InvocationDoesNotExist:
                    pass
                raise RuntimeError("authenticated image archive transfer did not complete") from None
            for n in range(20):
                try:
                    result=ssm.get_command_invocation(CommandId=cmd,InstanceId=host)
                except ssm.exceptions.InvocationDoesNotExist:
                    time.sleep(1); continue
                if result["Status"] not in ("Pending","InProgress","Delayed"): break
                time.sleep(1)
            assert result["Status"]=="Success"
            source=json.loads(result["StandardOutputContent"].splitlines()[-1])
            image_id=source["id"]
            assert re.fullmatch(r"sha256:[0-9a-f]{64}",image_id)
            subprocess.run(["docker","load","-i",archive],check=True,stdout=subprocess.DEVNULL)
            local=json.loads(subprocess.check_output(["docker","image","inspect",image_id],text=True))[0]
            assert local["Id"]==image_id and local["Architecture"]=="arm64" and local["RootFS"]["Layers"]==source["rootfs"]
        print("RUNTIME_CONFIG_AND_LAYERS_VERIFIED",component,flush=True)
        tag=f"rollback-{component}-{original.removeprefix('sha256:')}-{run}"
        dest=f"{REGISTRY}/{REPO}:{tag}"
        subprocess.run(["docker","tag",image_id,dest],check=True)
        subprocess.run(["docker","push",dest],check=True)
        recovered=manifest({"imageTag":tag})
        assert recovered and json.loads(recovered["imageManifest"])["config"]["digest"]==image_id
        digest=recovered["imageId"]["imageDigest"]
        print("RECOVERED_STAGING_ARTIFACT",component,digest,"ORIGINAL_MANIFEST_RESTORED",digest==original,flush=True)
    finally:
        if cmd:
            with contextlib.suppress(botocore.exceptions.ClientError): ssm.cancel_command(CommandId=cmd,InstanceIds=[host])
        if process and process.poll() is None:
            process.terminate()
            try: process.wait(8)
            except subprocess.TimeoutExpired: process.kill()
        with contextlib.suppress(botocore.exceptions.ClientError): ssm.terminate_session(SessionId=session["SessionId"])


for name,(revision,component) in POLICY.items():
    recover(locate(name,revision,component),component)