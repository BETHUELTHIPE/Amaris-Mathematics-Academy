"""Read-only navigation with one disposable non-deliverable staging identity."""

import hashlib
import json
import os
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from uuid import UUID

import boto3
from botocore.exceptions import ClientError

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
PROJECT = "atyhhjwwxgzeurnwayay"
MANAGEMENT = f"https://api.supabase.com/v1/projects/{PROJECT}"
AUTH = f"https://{PROJECT}.supabase.co/auth/v1"
ORIGINS = ("https://51.20.206.175", "https://16.171.164.5")
ROOT = Path(__file__).resolve().parents[2]
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def query(url, method, headers, acceptable, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(url, method=method, headers={**headers, "Content-Type": "application/json"}, data=data)
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            if response.status not in acceptable:
                raise RuntimeError("Staging Auth API returned an unexpected status")
            content = response.read(500_000)
            return json.loads(content) if content else None
    except HTTPError as error:
        raise RuntimeError(f"Staging Auth API returned HTTP {error.code}") from None


def staging_origin():
    for origin in ORIGINS:
        try:
            with build_opener(NoRedirect()).open(origin + "/login", timeout=8) as response:
                if response.status == 200 and response.geturl() == origin + "/login":
                    return origin
        except (URLError, TimeoutError):
            continue
    raise RuntimeError("No authorized staging origin has valid HTTPS")


def staging_revision():
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    ecs = boto3.client("ecs", region_name=REGION)
    ssm = boto3.client("ssm", region_name=REGION)
    service, = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"]
    history = ecs.list_service_deployments(cluster=CLUSTER, service=SERVICE, maxResults=1)["serviceDeployments"]
    if len(history) != 1 or history[0]["status"] != "SUCCESSFUL":
        raise RuntimeError("ECS has not completed the native staging release")
    arns = ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING")["taskArns"]
    replicas = ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"]
    tasks = [row for row in replicas if row["taskDefinitionArn"] == service["taskDefinition"] and row["healthStatus"] == "HEALTHY"]
    if not service["taskDefinition"].endswith("amaris-staging-admin-native-monitoring-full-candidate:15") or len(replicas) != 2 or len(tasks) != 2:
        raise RuntimeError("The navigation canary requires two healthy sole-revision staging replicas")
    expected = {
        "backend": os.environ["EXPECTED_LIBRARY_BACKEND_DIGEST"],
        "frontend": os.environ["EXPECTED_LIBRARY_FRONTEND_DIGEST"],
    }
    for task in tasks:
        image_digests = {row["name"]: row["imageDigest"] for row in task["containers"]}
        if any(not re.fullmatch(r"sha256:[a-f0-9]{64}", digest) or image_digests.get(name) != digest
               for name, digest in expected.items()):
            raise RuntimeError("The verified staging candidate is not on both staging replicas")
    target = tasks[0]
    backend, = [row for row in target["containers"] if row["name"] == "backend"]
    runtime = backend["runtimeId"]
    if not re.fullmatch(r"[0-9a-f]{64}", runtime):
        raise RuntimeError("Unexpected staging backend identifier")
    host, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[target["containerInstanceArn"]]
    )["containerInstances"]
    instance = host["ec2InstanceId"]
    return ssm, instance, runtime


def action(name, ids, tag, other_tag):
    assert set(ids) <= {"owner","other"}
    assert all(str(UUID(x)) == x for x in ids.values())
    assert re.fullmatch(r"[a-f0-9]{20}", tag) and re.fullmatch(r"[a-f0-9]{20}",other_tag)
    ssm, instance, runtime = staging_revision()
    code = f"IDS,TAG,OTHER_TAG,ACTION = {(ids,tag,other_tag,name)!r}\n"
    code += Path(__file__).with_name("staging_runtime_env.py").read_text()+"\n"+Path(__file__).with_name("homework_fixture.py").read_text()
    shell = f"timeout --kill-after=2 85 docker exec -i {runtime} python - <<'QA_HOMEWORK'\n{code}\nQA_HOMEWORK"
    command = ssm.send_command(InstanceIds=[instance], DocumentName="AWS-RunShellScript", TimeoutSeconds=60,
        Parameters={"commands":[shell],"executionTimeout":["92"]}, Comment=f"Stockholm synthetic homework fixture {name}")["Command"]["CommandId"]
    for _ in range(36):
        time.sleep(3)
        try:
            inv=ssm.get_command_invocation(CommandId=command, InstanceId=instance)
        except ClientError as err:
            if err.response["Error"]["Code"]!="InvocationDoesNotExist": raise
            continue
        if inv["Status"] in {"Pending","InProgress","Delayed"}: continue
        out=inv.get("StandardOutputContent","").splitlines()
        for line in out:
            if re.fullmatch(r"STUDENT_HOMEWORK_[A-Z_]+(?: [A-Z_]+)?",line):
                print(line,flush=True)
        if inv["Status"]!="Success" or f"STUDENT_HOMEWORK_FIXTURE_{name.upper()}_VERIFIED" not in out:
            error=inv.get("StandardErrorContent","")
            for label in ("AccessDenied","NoSuchBucket","NoCredentialsError","OperationalError","ProgrammingError","AssertionError","ModuleNotFoundError","RuntimeError"):
                if label in error: print("STUDENT_HOMEWORK_SANITIZED_REMOTE_ERROR",name,label,flush=True)
            raise RuntimeError("Exact synthetic fixture operation was not verified")
        if name=="readback" and "STUDENT_HOMEWORK_AWS_BYTES_AND_ANONYMOUS_DENIAL_VERIFIED" not in out:
            raise RuntimeError("Exact independent object verification marker missing")
        return
    raise TimeoutError("Synthetic fixture operation timed out")

def test_token(role, logins, ids, anon):
    email,password=logins[role]
    credentials=query(AUTH+"/token?grant_type=password","POST",{"apikey":anon},{200},{"email":email,"password":password})
    assert credentials["user"]["id"]==ids[role] and credentials["user"]["email"]==email
    assert credentials["user"].get("email_confirmed_at")
    return credentials["access_token"]

def backend_request(url, bearer, body=None, boundary=None):
    headers = {"Accept":"application/json"}
    if bearer: headers["Authorization"]="Bearer "+bearer
    if body is not None: headers["Content-Type"]="multipart/form-data; boundary="+boundary
    req = Request(url,method=("POST" if body is not None else "GET"),data=body,headers=headers)
    try:
        with build_opener(NoRedirect()).open(req,timeout=45) as response:
            return response.status, json.loads(response.read(15000))
    except HTTPError as e:
        return e.code, None

def backend_check(origin, logins, ids, tag, other_tag, anon):
    owner=test_token("owner",logins,ids,anon)
    other=test_token("other",logins,ids,anon)
    ref="QA-HOMEWORK-"+tag
    url=origin+"/api/v1/student/live-classes/bookings/"+ref+"/homework/"
    filename="qa-homework-"+tag+".txt"
    boundary="amaris-"+secrets.token_hex(18)
    payload=("Synthetic Amaris staging homework "+tag+"\n").encode()
    body=(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: text/plain\r\n\r\n'.encode()+payload+f'\r\n--{boundary}--\r\n'.encode())
    status, state=backend_request(url,owner)
    print("STUDENT_HOMEWORK_DIRECT_OWNER_STATE_HTTP",status,flush=True)
    assert status==200 and state["assigned"] and not state["submitted"]
    status,_=backend_request(url,None)
    assert status in (401,403), status
    status,_=backend_request(url,other)
    assert status in (403,404),status
    status,_=backend_request(url,other,body,boundary)
    assert status in (403,404),status
    print("STUDENT_HOMEWORK_DIRECT_OWNERSHIP_DENIED",status,flush=True)
    status,state=backend_request(url,owner,body,boundary)
    print("STUDENT_HOMEWORK_DIRECT_UPLOAD_HTTP",status,flush=True)
    assert status==201 and state["assigned"] and state["submitted"] and state["filename"]==filename, status
    action("readback",ids,tag,other_tag)
    status,state=backend_request(url,owner)
    assert status==200 and state["submitted"] and state["filename"]==filename
    print("STUDENT_HOMEWORK_DIRECT_END_TO_END_VERIFIED",flush=True)

def main():
    origin=staging_origin()
    staging_revision()
    token=os.environ.pop("SUPABASE_ACCESS_TOKEN","")
    assert token
    keys=query(MANAGEMENT+"/api-keys?reveal=true","GET",{"Authorization":"Bearer "+token},{200})
    key,=[entry["api_key"] for entry in keys if entry.get("name")=="service_role" and entry.get("api_key","").startswith("eyJ")]
    auth={"apikey":key,"Authorization":"Bearer "+key}
    tag, other_tag = secrets.token_hex(10), secrets.token_hex(10)
    ids, logins = {}, {}
    prepared=False
    try:
        for role, suffix in (("owner",tag),("other",other_tag)):
            email=f"student-navigation-{suffix}@amaris-staging.invalid"
            password=secrets.token_urlsafe(32)+"!9aA"
            user=query(AUTH+"/admin/users","POST",auth,{200,201},{"email":email,"password":password,"email_confirm":True,
                         "user_metadata":{"full_name":"Staging Student Homework QA","first_name":"Staging","last_name":"Student","qa_homework_marker":suffix}})
            assert user["email"]==email and user.get("user_metadata",{}).get("qa_homework_marker")==suffix
            ids[role],logins[role]=str(UUID(user["id"])),(email,password)
        prepared=True
        action("prepare",ids,tag,other_tag)
        anon,=[entry["api_key"] for entry in keys if entry.get("name")=="anon" and entry.get("api_key","").startswith("eyJ")]
        backend_check(origin, logins, ids, tag, other_tag, anon)
    finally:
        try:
            if prepared:
                action("cleanup",ids,tag,other_tag)
        finally:
            for role,uid in ids.items():
                existing=query(AUTH+"/admin/users/"+uid,"GET",auth,{200})
                assert existing["email"]==logins[role][0] and existing.get("user_metadata",{}).get("qa_homework_marker")== (tag if role=="owner" else other_tag)
                query(AUTH+"/admin/users/"+uid,"DELETE",auth,{200,204})
            print("STUDENT_HOMEWORK_SYNTHETIC_AUTH_CLEANED",str(len(ids)),flush=True)

try:
    main()
except Exception as error:
    print("STUDENT_HOMEWORK_RESULT_FAILED",type(error).__name__,flush=True)
    raise SystemExit(1) from None
