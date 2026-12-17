import hashlib, json, os, re, secrets, subprocess, time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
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
MANAGEMENT = f"https://api.supabase.com/v1/projects/{PROJECT}"
AUTH = f"https://{PROJECT}.supabase.co/auth/v1"
ROOT = Path(__file__).parent
TAG = "Tutor S3 QA " + secrets.token_hex(10)
STATE = {"video": {}, "library": {}}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kw):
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
                stderr=v.get("StandardErrorContent","")
                category=next((word for word in ("AccessDenied","NoSuchBucket","ModuleNotFoundError","ImportError","AssertionError") if word in stderr),"unknown")
                print("TUTOR_S3_BACKEND_GUARD "+params["action"]+" "+category)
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
    form=page.locator("form").filter(has=page.locator('input[name="password"]')).first
    form.locator('input[name="email"]').fill(email)
    form.locator('input[name="password"]').fill(password)
    form.locator('button[type="submit"]').click()
    try:
        page.wait_for_url(lambda u:urlsplit(u).netloc==urlsplit(origin).netloc and urlsplit(u).path.rstrip("/")=="/tutor/dashboard",wait_until="domcontentloaded",timeout=22000)
    except Exception:
        route=urlsplit(page.url).path.rstrip("/")
        known=route if route in {"/tutor/login","/tutor/dashboard","/tutor/verify-email","/login","/dashboard"} else "other"
        reason="rejected" if page.get_by_text("The email or password is incorrect",exact=False).filter(visible=True).count() else "unconfirmed"
        print("TUTOR_S3_LOGIN_BLOCKED "+known+" "+reason)
        raise
    print("TUTOR_S3_LOGIN_PASS approved tutor dashboard session")
    return context,page

def video(browser,page,origin,ready,video_file):
    page.goto(origin+"/tutor/dashboard/videos",wait_until="domcontentloaded")
    page.get_by_role("heading",name="Lesson videos",exact=True).wait_for()
    try:
        page.wait_for_load_state("networkidle",timeout=8000)
    except Exception:
        pass
    page.wait_for_timeout(1800)
    faults=[]
    def page_error(err):
        raw=str(err).lower()
        kind=next((x for x in ("hydration","not defined","minified react","cannot read properties","failed to fetch","content security policy") if x in raw),"unclassified")
        faults.append(kind)
    page.on("pageerror",page_error)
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
    native=True
    try:
        page.get_by_text("Lesson video submitted for review.",exact=True).wait_for(timeout=12000)
    except Exception:
        native=False
        print("TUTOR_S3_BLOCKED video browser request statuses="+",".join(map(str,statuses))+" S3 PUT="+str(STATE["video"].get("put_status"))+" client_errors="+",".join(faults[:8]))
        if statuses or STATE["video"].get("key"):
            return False
        # Distinguish a broken dashboard control from a broken storage
        # pipeline. This runs the same browser-origin API with the selected
        # synthetic file, and is reported separately from UI acceptance.
        stages=page.get_by_label("Video file").evaluate("""async (input,title) => {
          const file=input.files?.[0];
          if(!file) return ["no_file"];
          const call=async payload=>await fetch("/api/tutor-videos",{
             method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(payload)
          });
          const begin=await call({action:"start",provider:"s3",filename:file.name,title,size:file.size});
          if(!begin.ok) return ["start",begin.status];
          const ticket=await begin.json();
          let upload;
          try {upload=await fetch(ticket.url,{method:"PUT",headers:ticket.headers,body:file});}
          catch {return ["put","browser_network_failure"];}
          if(!upload.ok) return ["put",upload.status];
          const finish=await call({action:"finish",provider:"s3",submission:ticket.submission,ticket:ticket.ticket});
          return ["finish",finish.status];
        }""",TAG+" video")
        print("TUTOR_S3_BROWSER_API_STAGES "+str(stages))
        if stages not in (["finish",200],["finish",201]):
            return False
    assert STATE["video"].get("start_key")==STATE["video"]["key"]
    assert STATE["video"].get("put_status") in (200,201,204) and len(statuses)==2
    page.reload(wait_until="domcontentloaded")
    page.get_by_text(TAG+" video",exact=False).wait_for()
    result=runtime_call({"action":"verify","kind":"video","tag":TAG,"state":STATE["video"]})
    assert result["verified"] and public_no_read(bucket,STATE["video"]["key"])
    guest=browser.new_context()
    try:
        visitor=guest.new_page()
        reply=visitor.goto(origin+"/tutor/dashboard/videos",wait_until="domcontentloaded",timeout=12000)
        assert reply and urlsplit(visitor.url).path.rstrip("/")=="/tutor/login"
        assert not visitor.get_by_text(TAG,exact=False).count()
    finally:
        guest.close()
    print("TUTOR_S3_VIDEO_"+("UI_PASS" if native else "API_PASS_UI_FAILED")+" browser start PUT finish and reload; exact SHA256 and byte length; encrypted; anonymous S3 read denied")
    return native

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
    # Exercise the dashboard's normal upload handler but keep the synthetic
    # document in its supported unpublished draft state.
    upload.click()
    form=page.get_by_role("button",name="Upload to Library").locator("xpath=ancestor::form")
    draft=form.locator('input[name="is_published"]')
    if draft.count()!=1:
        print("TUTOR_S3_BLOCKED Library form has no controllable private draft field")
        return False
    draft.evaluate("(el) => { el.value='false'; }")
    doc=b"Amaris synthetic tutor-only S3 verification fixture\n"
    STATE["library"].update(bucket=ready["library_bucket"],digest=hashlib.sha256(doc).hexdigest(),length=len(doc))
    title=form.locator('input[name="title"]')
    title.fill(TAG+" document")
    form.locator('input[name="subject"]').fill("Mathematics")
    form.locator('select[name="resource_type"]').select_option("worksheet")
    for field in ("curriculum","level"):
        control=form.locator('select[name="'+field+'"]')
        if control.count():
            values=control.evaluate("(el) => [...el.options].filter(o => !o.disabled && o.value).map(o=>o.value)")
            if not values:
                print("TUTOR_S3_BLOCKED no approved tutor Library teaching scope available")
                return False
            control.select_option(values[0])
    form.locator('input[name="sharing_permitted"]').check()
    form.locator('input[name="file"]').set_input_files({"name":"synthetic-tutor-only.txt","mimeType":"text/plain","buffer":doc})
    def guard(route):
        if route.request.method!="POST":
            route.continue_()
            return
        body=route.request.post_data_buffer or b""
        if (TAG+" document").encode() in body and re.search(rb'name="is_published"\r\n\r\nfalse\r\n',body):
            STATE["library"]["attempted"]=True
            route.continue_()
        else:
            route.abort()
    target=origin+"/api/library/upload"
    page.route(target,guard)
    with page.expect_response(lambda r:r.url==target and r.request.method=="POST",timeout=20000) as got:
        form.get_by_role("button",name="Upload to Library").click()
    res=got.value
    if res.status not in (200,201):
        print("TUTOR_S3_BLOCKED Library dashboard upload returned HTTP "+str(res.status))
        return False
    body=res.json()
    STATE["library"]["id"]=str(UUID(str(body["id"])))
    result=runtime_call({"action":"verify","kind":"library","tag":TAG,"state":STATE["library"]})
    assert result["verified"] and public_no_read(STATE["library"]["bucket"],result["key"])
    page.reload(wait_until="domcontentloaded")
    page.get_by_text(TAG+" document",exact=False).wait_for(timeout=12000)
    print("TUTOR_S3_LIBRARY_PASS private draft via the dashboard; exact SHA256 and byte length; encrypted; anonymous S3 denied")
    return True

def main():
    token=os.environ.pop("SUPABASE_ACCESS_TOKEN","")
    assert token
    ready=runtime_call({"action":"preflight","tag":TAG})
    keys=query(MANAGEMENT+"/api-keys?reveal=true","GET",{"Authorization":"Bearer "+token},{200})
    key,=[entry["api_key"] for entry in keys if entry.get("name")=="service_role" and entry.get("api_key","").startswith("eyJ")]
    admin={"apikey":key,"Authorization":"Bearer "+key}
    marker=TAG.rsplit(" ",1)[-1]
    email=f"tutor-s3-audit-{marker}@amaris-staging.invalid"
    password=secrets.token_urlsafe(32)+"!9aA"
    user=query(AUTH+"/admin/users","POST",admin,{200,201},{
        "email":email,"password":password,"email_confirm":True,
        "user_metadata":{"full_name":"Synthetic Tutor Storage QA","qa_storage_marker":marker}
    })
    user_id=str(UUID(user["id"]))
    try:
        assert user["email"]==email and user.get("user_metadata",{}).get("qa_storage_marker")==marker
        runtime_call({"action":"seed_identity","tag":TAG,"user_id":user_id})
        acceptance(email,password,ready)
    finally:
        try:
            existing=query(AUTH+"/admin/users/"+user_id,"GET",admin,{200})
            assert existing["email"]==email and existing.get("user_metadata",{}).get("qa_storage_marker")==marker
            query(AUTH+"/admin/users/"+user_id,"DELETE",admin,{200,204})
            print("TUTOR_S3_SYNTHETIC_AUTH_REMOVED")
        finally:
            r=runtime_call({"action":"cleanup_identity","tag":TAG,"user_id":user_id})
            assert r["clean"]
            print("TUTOR_S3_SYNTHETIC_DJANGO_REMOVED")

def acceptance(email,password,ready):
    print("TUTOR_S3_CONFIG video_s3="+str(bool(ready["video_bucket"]))+" library_s3="+str(bool(ready["library_bucket"]))+" library_provider="+ready["library_provider"])
    fixture=Path(os.environ["RUNNER_TEMP"])/"synthetic-s3-tutor.mp4"
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-f","lavfi","-i","color=c=blue:s=96x96:r=12","-t","1","-c:v","libx264","-pix_fmt","yuv420p",str(fixture)],check=True)
    failed=False
    with sync_playwright() as runtime:
        browser=runtime.chromium.launch()
        origin=None
        safe=[]
        for index,o in enumerate(ORIGINS):
            try:
                with build_opener(NoRedirect()).open(o+"/tutor/login",timeout=8) as v:
                    assert v.status==200 and v.geturl()==o+"/tutor/login"
                safe.append(o)
                req=Request(o+"/api/tutor-videos",method="POST",data=b"",headers={"Origin":o,"Content-Type":"text/plain"})
                try:
                    with build_opener(NoRedirect()).open(req,timeout=8) as reply:
                        answer=reply.status
                except HTTPError as e:
                    answer=e.code
                print("TUTOR_S3_PUBLIC_ORIGIN_GUARD",index,answer)
                if answer==415 and origin is None:
                    origin=o
            except (OSError,AssertionError):
                continue
        origin=origin or next(iter(safe),None)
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
                if STATE["library"].get("attempted"):
                    r=runtime_call({"action":"cleanup","kind":"library","tag":TAG,"state":STATE["library"]})
                    assert r["clean"]
                    print("TUTOR_S3_LIBRARY_CLEANUP scoped draft and object version removed or already absent")
            finally:
                context.close()
                browser.close()
    if failed:
        raise SystemExit("One or more tutor upload checks could not be verified")

def cleanup_runner():
    target()
    fixture=Path(os.environ["RUNNER_TEMP"])/"synthetic-s3-tutor-recovery.mp4"
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-f","lavfi","-i","color=c=blue:s=96x96:r=12","-t","1","-c:v","libx264","-pix_fmt","yuv420p",str(fixture)],check=True)
    raw=fixture.read_bytes()
    expected=hashlib.sha256(raw).hexdigest()
    result=runtime_call({"action":"find_abandoned","tag":TAG})
    items=result["items"]
    print("TUTOR_S3_CLEANUP_SCOPED_ROWS",len(items))
    s3=boto3.client("s3",region_name=REGION)
    for item in items:
        bucket=item["bucket"]; key=item["key"]
        assert re.fullmatch(r"amaris[a-z0-9.-]*stag(?:ing)?[a-z0-9.-]+",bucket)
        assert re.fullmatch(r"academy-media/videos/[0-9a-f]{32}\.mp4",key)
        from botocore.exceptions import ClientError
        obj=None
        try:
            obj=s3.get_object(Bucket=bucket,Key=key,ExpectedBucketOwner=ACCOUNT)
        except ClientError as e:
            if e.response["Error"]["Code"] not in {"NoSuchKey","404","NotFound"}:
                print("TUTOR_S3_CLEANUP_RUNNER_GET_BLOCKED "+e.response["Error"]["Code"])
                raise
        if obj:
            assert obj["ContentLength"]==len(raw) and obj["ContentType"]=="video/mp4" and obj.get("ServerSideEncryption") in ("AES256","aws:kms")
            with obj["Body"] as stream:
                remote=stream.read(len(raw)+1)
            assert hashlib.sha256(remote).hexdigest()==expected
            assert public_no_read(bucket,key)
            print("TUTOR_S3_BROWSER_STORAGE_PASS exact uploaded MP4 bytes and SHA256; private with unsigned read denied; unpublished owner row")
            args={"Bucket":bucket,"Key":key,"ExpectedBucketOwner":ACCOUNT}
            version=obj.get("VersionId")
            if version:
                args["VersionId"]=version
            try:
                removed=s3.delete_object(**args)
            except ClientError as e:
                if not version or e.response["Error"]["Code"] not in {"AccessDenied","AccessDeniedException"}:
                    print("TUTOR_S3_CLEANUP_RUNNER_DELETE_BLOCKED "+e.response["Error"]["Code"])
                    raise
                args.pop("VersionId")
                removed=s3.delete_object(**args)
                assert removed.get("DeleteMarker")
                print("TUTOR_S3_CLEANUP_DELETE_MARKER_SET prior noncurrent encrypted object version retained")
            assert removed["ResponseMetadata"]["HTTPStatusCode"]==204
            try:
                s3.head_object(Bucket=bucket,Key=key,ExpectedBucketOwner=ACCOUNT)
                raise RuntimeError("Unexpected live object after cleanup")
            except ClientError as e:
                assert e.response["Error"]["Code"] in {"NoSuchKey","404","NotFound"}
            print("TUTOR_S3_CLEANUP_EXACT_OBJECT_REMOVED")
        cleaned=runtime_call({"action":"remove_abandoned","tag":TAG,"item":item})
        assert cleaned["clean"]
        print("TUTOR_S3_CLEANUP_EXACT_UNPUBLISHED_ROW_AND_SYNTHETIC_TUTOR_REMOVED")

try:
    cleanup_runner()
except Exception:
    raise SystemExit("Scoped cleanup did not complete; no private details emitted.") from None
