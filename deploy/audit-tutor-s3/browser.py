import hashlib, json, os, re, secrets, subprocess, time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
from uuid import UUID

import boto3
from playwright.sync_api import sync_playwright

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
REV = "amaris-staging-admin-native-monitoring-full-candidate:15"
IMAGES = {"frontend":"sha256:dd30f74d2b42fa1006107055e28fb2e6c174406a200a52a747a32d7dddfb8ecc",
          "backend":"sha256:4b8457e360b38297b5902102910937ea37695f2f5a19dba3856ad2160e9acbdb"}
ORIGINS = ("https://51.20.206.175", "https://16.171.164.5")
PROJECT = "atyhhjwwxgzeurnwayay"
ROOT = Path(__file__).parent
TAG = "Tutor S3 QA " + secrets.token_hex(10)
STATE = {"video": {}, "library": {}}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kw):
        return None

def target():
    az = boto3.Session(region_name=REGION)
    assert az.client("sts").get_caller_identity()["Account"] == ACCOUNT
    ecs = az.client("ecs")
    svc, = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"]
    assert svc["taskDefinition"].endswith("/" + REV)
    assert svc["desiredCount"] == svc["runningCount"] == 2 and svc["pendingCount"] == 0
    assert len(svc["deployments"]) == 1
    ids = ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE)["taskArns"]
    live = ecs.describe_tasks(cluster=CLUSTER, tasks=ids)["tasks"]
    assert len(live) == 2
    for item in live:
        assert item["taskDefinitionArn"] == svc["taskDefinition"] and item["healthStatus"] == "HEALTHY"
        digests = {c["name"]: c.get("imageDigest") for c in item["containers"]}
        assert all(digests.get(k) == v for k, v in IMAGES.items())
    one = sorted(live, key=lambda t:t["taskArn"])[0]
    host, = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=[one["containerInstanceArn"]])["containerInstances"]
    backend, = [c for c in one["containers"] if c["name"] == "backend"]
    assert re.fullmatch(r"[0-9a-f]{64}", backend["runtimeId"])
    return az, host["ec2InstanceId"], backend["runtimeId"]

def runtime_call(params):
    az, host, runtime = target()
    payload = "PAYLOAD = " + repr(params) + "\n" + (ROOT / "staging_runtime_env.py").read_text() + "\n" + (ROOT / "fixture.py").read_text()
    command = f"timeout --kill-after=2 50 docker exec -i {runtime} python - <<'TUTOR_S3_QA'\n{payload}\nTUTOR_S3_QA"
    ssm = az.client("ssm")
    cid = ssm.send_command(InstanceIds=[host],DocumentName="AWS-RunShellScript",TimeoutSeconds=65,
        Parameters={"commands":[command],"executionTimeout":["58"]},
        Comment="Verify and clean one scoped synthetic tutor workflow fixture")["Command"]["CommandId"]
    try:
        for _ in range(30):
            time.sleep(2)
            try:
                v = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
            except ssm.exceptions.InvocationDoesNotExist:
                continue
            if v["Status"] in ("Pending","InProgress","Delayed"):
                continue
            output = [line.split(" ",1)[1] for line in v.get("StandardOutputContent","").splitlines() if line.startswith("AUDIT_JSON ")]
            if v["Status"] != "Success" or len(output) != 1:
                raise RuntimeError("Pinned backend operation did not complete: "+params["action"])
            return json.loads(output[0])
        raise RuntimeError("Pinned backend operation timed out")
    finally:
        if 'v' not in locals() or v["Status"] in ("Pending","InProgress","Delayed"):
            ssm.cancel_command(CommandId=cid,InstanceIds=[host])

def public_no_read(bucket, key):
    try:
        from urllib.parse import quote
        with build_opener(NoRedirect()).open(f"https://{bucket}.s3.{REGION}.amazonaws.com/{quote(key,safe='/')}",timeout=9) as resp:
            return False
    except HTTPError as e:
        return e.code == 403

def valid_url(url, bucket):
    p = urlsplit(url)
    assert p.scheme == "https" and p.hostname in {f"{bucket}.s3.{REGION}.amazonaws.com", f"{bucket}.s3.amazonaws.com"}
    assert p.username is p.password is p.port is None
    k = unquote(p.path.lstrip("/"))
    assert re.fullmatch(r"academy-media/videos/[0-9a-f]{32}\.mp4", k)
    return k

def sign_in(browser,origin,email,password):
    context = browser.new_context(viewport={"width":390,"height":900})
    page = context.new_page()
    page.set_default_timeout(15000)
    page.goto(origin+"/tutor/login",wait_until="domcontentloaded")
    page.locator('input[name="email"]').fill(email)
    page.locator('input[name="password"]').fill(password)
    page.get_by_role("button",name="Sign in to tutor dashboard").click()
    page.wait_for_url(origin+"/tutor/dashboard",timeout=22000)
    return context,page

def video(browser,page,origin,ready,video_file):
    page.goto(origin+"/tutor/dashboard/videos",wait_until="domcontentloaded")
    page.get_by_role("heading",name="Lesson videos",exact=True).wait_for()
    if not ready["video_bucket"] or not page.get_by_label("Upload destination").count():
        print("TUTOR_S3_BLOCKED video upload unavailable on current ECS")
        return False
    bucket = ready["video_bucket"]
    expected = hashlib.sha256(video_file.read_bytes()).hexdigest()
    STATE["video"]["bucket"] = bucket
    STATE["video"]["digest"] = expected
    STATE["video"]["length"] = video_file.stat().st_size
    statuses = []
    def put(route):
        req = route.request
        if req.method in ("OPTIONS","GET","HEAD"):
            route.continue_()
            return
        try:
            assert req.method == "PUT" and not STATE["video"].get("key")
            STATE["video"]["key"] = valid_url(req.url,bucket)
            route.continue_()
        except Exception:
            route.abort()
    def response(res):
        origin_path = res.url.split("?",1)[0]
        if res.request.method == "POST" and origin_path == origin+"/api/tutor-videos":
            statuses.append(res.status)
            if res.status in (200,201):
                body=res.json()
                if "submission" in body and "url" in body:
                    assert str(UUID(str(body["submission"]))) == str(body["submission"])
                    STATE["video"]["id"] = str(body["submission"])
                    STATE["video"]["start_key"] = valid_url(body["url"],bucket)
            return
        if res.request.method == "PUT" and urlsplit(res.url).hostname in {f"{bucket}.s3.{REGION}.amazonaws.com", f"{bucket}.s3.amazonaws.com"}:
            STATE["video"]["put_status"] = res.status
    page.route(re.compile(r"https://[^/]+\.amazonaws\.com/.*"),put)
    page.on("response",response)
    page.get_by_label("Upload destination").select_option("s3")
    page.get_by_label("Lesson title").fill(TAG+" video")
    page.get_by_label("Video file").set_input_files(str(video_file))
    page.get_by_role("button",name="Upload for review").click()
    try:
        page.get_by_text("Lesson video submitted for review.",exact=True).wait_for(timeout=27000)
    except Exception:
        print("TUTOR_S3_BLOCKED video browser request statuses="+",".join(map(str,statuses))+" S3 PUT="+str(STATE["video"].get("put_status")))
        return False
    assert STATE["video"].get("start_key")==STATE["video"]["key"]
    assert STATE["video"].get("put_status") in (200,201,204) and len(statuses)==2
    page.reload(wait_until="domcontentloaded")
    page.get_by_text(TAG+" video",exact=False).wait_for()
    result=runtime_call({"action":"verify","kind":"video","tag":TAG,"state":STATE["video"]})
    assert result["verified"] and public_no_read(bucket,STATE["video"]["key"])
    guest=browser.new_context()
    try:
        r=guest.request.get(origin+"/api/tutor-videos",max_redirects=0)
        assert r.status in (401,403,404,307,302) and TAG not in r.text()
    finally:
        guest.close()
    print("TUTOR_S3_VIDEO_PASS browser start PUT finish and reload; exact SHA256 and byte length; encrypted; anonymous S3 read denied")
    return True

def library(browser,page,origin,ready):
    page.goto(origin+"/tutor/dashboard/library",wait_until="domcontentloaded")
    page.get_by_role("heading",name="Library",exact=True).wait_for()
    page.wait_for_timeout(2000)
    upload=page.get_by_text("Upload a document for students",exact=True)
    if not upload.count():
        print("TUTOR_S3_BLOCKED Library upload control not offered to approved synthetic tutor")
        return False
    if not ready["library_bucket"]:
        print("TUTOR_S3_NOT_APPLICABLE Tutor Library default storage on this release is not private AWS S3")
        return True
    print("TUTOR_S3_BLOCKED Library only offers publication to students; private storage write test not run")
    return False

def main():
    email=os.environ.pop("TUTOR_EMAIL","")
    password=os.environ.pop("TUTOR_PASSWORD","")
    assert email and password
    ready=runtime_call({"action":"preflight","tag":TAG})
    print("TUTOR_S3_CONFIG video_s3="+str(bool(ready["video_bucket"]))+" library_s3="+str(bool(ready["library_bucket"])))
    fixture=Path(os.environ["RUNNER_TEMP"])/"synthetic-s3-tutor.mp4"
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-f","lavfi","-i","color=c=blue:s=96x96:r=12","-t","1","-c:v","libx264","-pix_fmt","yuv420p",str(fixture)],check=True)
    failed=False
    with sync_playwright() as runtime:
        browser=runtime.chromium.launch()
        origin=None
        for o in ORIGINS:
            try:
                with build_opener(NoRedirect()).open(o+"/tutor/login",timeout=8) as v:
                    if v.status==200 and v.geturl()==o+"/tutor/login":
                        origin=o
                        break
            except OSError:
                pass
        assert origin
        context,page=sign_in(browser,origin,email,password)
        try:
            for operation,args in ((video,(browser,page,origin,ready,fixture)),(library,(browser,page,origin,ready))):
                try:
                    failed=not operation(*args) or failed
                except Exception:
                    print("TUTOR_S3_BLOCKED "+operation.__name__+" failed a staging-only verification check")
                    failed=True
        finally:
            try:
                if STATE["video"].get("key") or STATE["video"].get("id"):
                    r=runtime_call({"action":"cleanup","kind":"video","tag":TAG,"state":STATE["video"]})
                    assert r["clean"]
                    print("TUTOR_S3_VIDEO_CLEANUP scoped unpublished row and S3 version removed or already absent")
            finally:
                context.close()
                browser.close()
    if failed:
        raise SystemExit("One or more tutor upload checks could not be verified")

try:
    main()
except Exception:
    raise SystemExit("Tutor upload audit stopped at a staging guard; no URLs or credentials emitted") from None
