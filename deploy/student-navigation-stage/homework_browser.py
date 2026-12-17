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
from playwright.sync_api import expect, sync_playwright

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

def browser_check(origin, logins, tag, ids, other_tag):
    ref = "QA-HOMEWORK-"+tag
    route = "/book-online-live-class/confirmation?reference="+ref
    name = "qa-homework-"+tag+".txt"
    payload = ("Synthetic Amaris staging homework "+tag+"\n").encode()
    with sync_playwright() as pw:
        chromium = pw.chromium.launch()
        def login(role):
            context = chromium.new_context(viewport={"width":390,"height":844},locale="en-ZA")
            page = context.new_page()
            page.set_default_timeout(15000)
            page.goto(origin+"/login?next=%2Fdashboard",wait_until="domcontentloaded")
            form = page.locator("form").filter(has=page.locator('input[name="password"]')).first
            form.locator('input[name="email"]').fill(logins[role][0])
            form.locator('input[name="password"]').fill(logins[role][1])
            form.locator('button[type="submit"]').first.click()
            try:
                page.wait_for_url(lambda u:urlsplit(u).path=="/dashboard",timeout=22000)
            except Exception:
                print("STUDENT_HOMEWORK_TEST_LOGIN_BLOCKED",role,flush=True)
                raise
            print("STUDENT_HOMEWORK_TEST_LOGIN_OK",role,flush=True)
            return page
        owner = login("owner")
        response = owner.goto(origin+route,wait_until="domcontentloaded")
        print("STUDENT_HOMEWORK_OWNER_PAGE", response.status,flush=True)
        form = owner.locator('form').filter(has=owner.locator('input[type="file"][name="file"]'))
        owner.get_by_role("heading",name="Your homework").wait_for()
        form.locator('input[name="file"]').set_input_files({"name":name,"mimeType":"text/plain","buffer":payload})
        with owner.expect_response(lambda r: r.request.method=="POST" and urlsplit(r.url).path=="/api/homework/"+ref,timeout=100000) as request:
            form.get_by_role("button",name="Submit homework privately").click(no_wait_after=True)
        observed = request.value
        headers = observed.request.all_headers()
        print("STUDENT_HOMEWORK_FORM_HTTP",observed.status,flush=True)
        print("STUDENT_HOMEWORK_BROWSER_ORIGIN_MATCH",headers.get("origin")==origin,"referer_same_site="+str(headers.get("referer","").startswith(origin+"/")),flush=True)
        if observed.status != 303:
            detail = observed.text().lower()
            reason = next((code for phrase,code in (
                ("submit homework from the academy website","FRONTEND_ORIGIN_GUARD"),
                ("homework is not available for this booking","FRONTEND_UPSTREAM_ENTITLEMENT"),
                ("homework is not open","FRONTEND_STATE_GUARD"),
                ("csrf","CSRF_REJECTED"),
                ("authentication","AUTH_REQUIRED"),("access denied","ACCESS_DENIED")
            ) if phrase in detail),"UNCLASSIFIED")
            print("STUDENT_HOMEWORK_BROWSER_DECLINED",reason,flush=True)
            raise RuntimeError("Browser did not accept valid synthetic upload")
        owner.wait_for_url(lambda u: "homework=saved" in u,timeout=18000)
        expect(owner.get_by_text("Submitted: "+name)).to_be_visible()
        print("STUDENT_HOMEWORK_BROWSER_UPLOAD_OK",flush=True)
        action("readback",ids,tag,other_tag)
        other = login("other")
        denial = other.goto(origin+route,wait_until="domcontentloaded")
        assert not other.get_by_role("heading",name="Your homework").is_visible()
        status = other.evaluate("""async (reference) => {
          const form = new FormData();
          form.set("file",new File(["not stored"],"denied.txt",{type:"text/plain"}));
          return (await fetch("/api/homework/"+reference,{method:"POST",body:form,redirect:"manual"})).status;
        }""",ref)
        assert status in (403,404), status
        print("STUDENT_HOMEWORK_OTHER_STUDENT_DENIED",status,flush=True)
        owner.reload(wait_until="domcontentloaded")
        expect(owner.get_by_text("Submitted: "+name)).to_be_visible()
        print("STUDENT_HOMEWORK_OWNER_RELOAD_OK",flush=True)
        chromium.close()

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
        browser_check(origin,logins,tag,ids,other_tag)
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
