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


def cleanup_application(user_id, tag):
    if not re.fullmatch(r"[a-z0-9]{20}", tag) or str(UUID(user_id)) != user_id:
        raise RuntimeError("Invalid synthetic cleanup identity")
    action = "cleanup"
    ssm, instance, runtime = staging_revision()
    fixture_source = (
        f"USER_ID, TAG, ACTION = {(user_id, tag, action)!r}\n"
        + Path(__file__).with_name("staging_runtime_env.py").read_text()
        + "\n"
        + Path(__file__).with_name("cleanup_student.py").read_text()
    )
    command = f"timeout --kill-after=2 35 docker exec -i {runtime} python - <<'QA_FIXTURE'\n{fixture_source}\nQA_FIXTURE"
    command_id = ssm.send_command(
        InstanceIds=[instance], DocumentName="AWS-RunShellScript", TimeoutSeconds=45,
        Parameters={"commands": [command], "executionTimeout": ["40"]},
        Comment=f"Staging synthetic navigation fixture {action}",
    )["Command"]["CommandId"]
    for _ in range(19):
        time.sleep(3)
        try:
            invocation = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance)
        except ClientError as error:
            if error.response["Error"]["Code"] != "InvocationDoesNotExist":
                raise
            continue
        state = invocation["Status"]
        if state in {"Pending", "InProgress", "Delayed"}:
            continue
        marker = f"STUDENT_NAVIGATION_FIXTURE_{action.upper()}_VERIFIED"
        if state != "Success" or marker not in invocation.get("StandardOutputContent", "").splitlines():
            raise RuntimeError(f"Staging navigation fixture {action} failed ({state})")
        return
    raise TimeoutError("Staging paid fixture operation timed out")


def acceptance(origin, email, password):
    routes = {
        "/dashboard": r"Welcome|Student.workspace",
        "/dashboard/account": r"Profile.*security|Your details",
        "/dashboard/orders": r"Orders.*payments|Order history",
        "/dashboard/notifications": r"Notifications|Recent updates",
        "/dashboard/library": r"Library",
        "/dashboard/exam-papers": r"Past papers|Exam papers",
        "/book-online-live-class": r"^Choose your programme, topic and tutor time\.$",
        "/request-a-video": r"Send the exact mathematics work|Request a video",
    }
    issues = []
    with sync_playwright() as runtime:
        firefox = runtime.chromium.launch()
        try:
            with firefox.new_context(viewport={"width":390,"height":844}, locale="en-ZA",
                  timezone_id="Africa/Johannesburg", reduced_motion="reduce") as context:
                page = context.new_page()
                page.set_default_timeout(10000)
                page.goto(origin+"/login?next=%2Fdashboard", wait_until="domcontentloaded",timeout=17000)
                form=page.locator("form").filter(has=page.locator('input[name="password"]')).first
                form.locator('input[name="email"]').fill(email)
                form.locator('input[name="password"]').fill(password)
                form.locator('button[type="submit"]').first.click()
                try:
                    page.wait_for_url(lambda target: urlsplit(target).path=="/dashboard",timeout=23000)
                except Exception:
                    route=urlsplit(page.url).path
                    symbol = route if route in {"/login","/verify-email","/login/code","/error/429","/errors/429","/account/complete-profile","/dashboard/learning-profile"} else "unknown"
                    rejected=page.get_by_text("The email or password is incorrect",exact=False).first.is_visible()
                    print("STUDENT_EPHEMERAL_SIGNIN_REDIRECT",symbol,"credential_rejected="+str(rejected))
                    raise RuntimeError("Synthetic staging account did not establish a dashboard session") from None
                print("STUDENT_EPHEMERAL_LOGIN_OK",flush=True)
                for route, heading in routes.items():
                    try:
                        response=page.goto(origin+route,wait_until="domcontentloaded",timeout=17000)
                        if not response or response.status!=200 or urlsplit(page.url).path!=route:
                            issues.append(route+" navigation")
                            continue
                        page.get_by_role("heading",name=re.compile(heading,re.I)).first.wait_for(state="visible",timeout=6500)
                        for width in (390,1440):
                            page.set_viewport_size({"width":width,"height":900})
                            if not page.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 2"):
                                issues.append(route+" layout "+str(width))
                        if page.get_by_text(re.compile("temporarily unavailable|We could not load your course shelf",re.I)).first.is_visible():
                            issues.append(route+" service unavailable")
                        print("STUDENT_EPHEMERAL_ROUTE_OK",route,flush=True)
                    except Exception:
                        issues.append(route+" heading or browser assertion")
                page.goto(origin+"/dashboard",wait_until="domcontentloaded",timeout=15000)
                page.reload(wait_until="domcontentloaded")
                if urlsplit(page.url).path!="/dashboard":
                    issues.append("session after reload")
        finally:
            firefox.close()
    for issue in issues:
        print("STUDENT_EPHEMERAL_ISSUE",issue,flush=True)
    if issues:
        raise RuntimeError("One or more signed-in staging assertions failed")


def main():
    origin=staging_origin()
    staging_revision()
    token=os.environ.pop("SUPABASE_ACCESS_TOKEN","")
    assert token
    keys=query(MANAGEMENT+"/api-keys?reveal=true","GET",{"Authorization":"Bearer "+token},{200})
    key,=[entry["api_key"] for entry in keys if entry.get("name")=="service_role" and entry.get("api_key","").startswith("eyJ")]
    admin={"apikey":key,"Authorization":"Bearer "+key}
    tag=secrets.token_hex(10)
    email=f"student-navigation-{tag}@amaris-staging.invalid"
    password=secrets.token_urlsafe(32)+"!9aA"
    user=query(AUTH+"/admin/users","POST",admin,{200,201},{
        "email":email,"password":password,"email_confirm":True,
        "user_metadata":{"full_name":"Staging Student Navigation QA","first_name":"Staging","last_name":"QA","qa_navigation_marker":tag}
    })
    user_id=str(UUID(user["id"]))
    if user["email"]!=email or user.get("user_metadata",{}).get("qa_navigation_marker")!=tag:
        raise RuntimeError("Unexpected synthetic identity, no login attempted")
    try:
        acceptance(origin,email,password)
    finally:
        try:
            existing=query(AUTH+"/admin/users/"+user_id,"GET",admin,{200})
            assert existing["email"]==email and existing.get("user_metadata",{}).get("qa_navigation_marker")==tag
            query(AUTH+"/admin/users/"+user_id,"DELETE",admin,{200,204})
            print("STUDENT_EPHEMERAL_AUTH_REMOVED",flush=True)
        finally:
            cleanup_application(user_id,tag)
            print("STUDENT_EPHEMERAL_APPLICATION_CLEANUP_VERIFIED",flush=True)


if __name__=="__main__":
    try:
        main()
    except Exception as exception:
        raise SystemExit("Synthetic staging acceptance stopped ("+type(exception).__name__+"). See sanitized markers.") from None
