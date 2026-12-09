"""Actual signed-in browser acceptance using a disposable staging-only account."""
import hashlib
import io
import json
import os
import re
import secrets
import urllib.request
import urllib.error
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit
import boto3
from botocore.exceptions import ClientError
import psycopg
from dotenv import dotenv_values
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

PROJECT="atyhhjwwxgzeurnwayay"
ORIGIN="https://16.171.164.5"
BASE=f"https://{PROJECT}.supabase.co/auth/v1/admin/users"
SHA="89ae4dd9a0d934b04da37b6afcc26572daedb41e"
ACCOUNT="110156539003"
BACK_DIGEST="sha256:1e0784e76c3414081278edb11b15a769a41f10851846ac626326eecf211640a1"
FRONT_DIGEST="sha256:9c168fd1861c84dcce5634d1f905b3fd0051f1227d8350d81119a5900bbad488"
PREVIOUS_SHA="6005d136521293c77ae1eb8e99bd822ad9e3ebee"

def annotate(level, message):
    """Print a plain line and a GitHub annotation. Annotations survive when job logs are unreadable.
    Only stage names, HTTP status codes and our own assertion text are ever passed in: never credentials."""
    print(message, flush=True)
    print(f"::{level} title=Tutor dashboard gate::{message}", flush=True)


def request(url, headers=None, method="GET", data=None):
    req=urllib.request.Request(url,headers={"Accept":"application/json",**(headers or {}),**({"Content-Type":"application/json"} if data is not None else {})},method=method,data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(req,timeout=20) as reply:
        raw=reply.read()
        return json.loads(raw) if raw else None

def runtime(require_stable=True):
    s=boto3.Session(region_name="eu-north-1")
    assert s.client("sts").get_caller_identity()["Account"]==ACCOUNT, "unexpected AWS account"
    ecs=s.client("ecs")
    svc=ecs.describe_services(cluster="amaris-ecs-staging",services=["amaris-web-staging-stateless"])["services"][0]
    if require_stable:
        assert svc["runningCount"]==2 and not svc["pendingCount"], "staging ECS web replica counts differ"
    cluster="amaris-ecs-staging"
    arns=ecs.list_tasks(cluster=cluster, serviceName=svc["serviceName"], desiredStatus="RUNNING")["taskArns"]
    tasks=ecs.describe_tasks(cluster=cluster,tasks=arns)["tasks"] if arns and require_stable else []
    expected={"backend":BACK_DIGEST,"frontend":FRONT_DIGEST}
    if require_stable:
        assert len(tasks)==2 and all(t["healthStatus"]=="HEALTHY" and t["taskDefinitionArn"]==svc["taskDefinition"] and expected.items() <= {c["name"]:c.get("imageDigest") for c in t["containers"]}.items() for t in tasks), "Live ECS replicas do not match the tested backend and frontend."
        group,=[lb["targetGroupArn"] for lb in svc["loadBalancers"]]
        targets=s.client("elbv2").describe_target_health(TargetGroupArn=group)["TargetHealthDescriptions"]
        assert sum(row["TargetHealth"]["State"]=="healthy" for row in targets)==2, "ALB does not have two healthy web targets"
    task=ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
    backend,=[c for c in task["containerDefinitions"] if c["name"]=="backend"]
    ref,=[x["valueFrom"] for x in backend["secrets"] if x["name"]=="AMARIS_RUNTIME_ENV"]
    if ref.startswith(f"arn:aws:ssm:eu-north-1:{ACCOUNT}:parameter/") or ref.startswith("/amaris/aws-staging/"):
        raw=s.client("ssm").get_parameter(Name=ref,WithDecryption=True)["Parameter"]["Value"]
    elif ref.startswith(f"arn:aws:secretsmanager:eu-north-1:{ACCOUNT}:secret:"):
        raw=s.client("secretsmanager").get_secret_value(SecretId=ref)["SecretString"]
    else:
        raise RuntimeError("Unsupported secret reference")
    config=dotenv_values(stream=io.StringIO(raw),interpolate=False)
    assert config.get("SUPABASE_PROJECT_REF")==PROJECT, "unexpected staging project reference"
    url=urlsplit(config["DATABASE_URL"])
    assert url.hostname==f"db.{PROJECT}.supabase.co" or (url.hostname.endswith(".pooler.supabase.com") and url.username.endswith("."+PROJECT)), "unexpected staging database hostname"
    return config


bucket=f"amaris-mathematics-academy-media-stage-{ACCOUNT}-eu-north-1"
s3=boto3.Session(region_name="eu-north-1").client("s3")
scratch=Path(os.environ["RUNNER_TEMP"])
journal=scratch/"tutor-video-cleanup.json"
clip=scratch/"qa-video.mp4"

def record(ledger):
    tmp=journal.with_suffix(".partial")
    tmp.write_text(json.dumps(ledger))
    tmp.replace(journal)

def auth_headers(config):
    key=config.get("SUPABASE_SERVICE_ROLE_KEY") or config.get("SUPABASE_SECRET_KEY")
    if not key and os.getenv("SUPABASE_AUTH_MANAGEMENT_TOKEN"):
        keys=request(f"https://api.supabase.com/v1/projects/{PROJECT}/api-keys",{"Authorization":"Bearer "+os.environ["SUPABASE_AUTH_MANAGEMENT_TOKEN"]})
        key=next((k.get("api_key") for k in keys if k.get("name")=="service_role"),None)
    assert key, "No staging-only service key for the disposable test account"
    return {"apikey":key,"Authorization":"Bearer "+key}

def cleanup():
    if not journal.exists():
        return
    ledger=json.loads(journal.read_text())
    title=ledger["title"]
    assert re.fullmatch("qa-browser-video-[a-f0-9]{32}",title)
    config=runtime(require_stable=False)
    errors=[]
    key=ledger.get("s3_key")
    if key:
        try:
            assert re.fullmatch(r"academy-media/videos/[a-f0-9-]{32,36}\.mp4",key)
            info={"Bucket":bucket,"Key":key,"ExpectedBucketOwner":ACCOUNT}
            try:
                meta=s3.head_object(**info)
            except ClientError as exc:
                if exc.response["Error"]["Code"] not in {"404","NotFound","NoSuchKey"}:
                    raise
            else:
                version=meta["VersionId"]
                assert version not in ("","null","None") and meta["ContentType"]=="video/mp4"
                body=s3.get_object(**info,VersionId=version,IfMatch=meta["ETag"])["Body"].read(meta["ContentLength"]+1)
                assert hashlib.sha256(body).hexdigest()==ledger["sha"]
                s3.delete_object(**info,VersionId=version)
                try:
                    s3.head_object(**info,VersionId=version)
                except ClientError as gone:
                    assert gone.response["Error"]["Code"] in {"404","NotFound","NoSuchVersion"}
                else:
                    raise AssertionError("S3 fixture still exists")
                print("PASS: exact disposable S3 video version removed.",flush=True)
        except Exception as exc:
            errors.append("S3:"+type(exc).__name__)
    try:
        with psycopg.connect(config["DATABASE_URL"],sslmode="require",autocommit=True,connect_timeout=10) as db:
            with db.transaction():
                email=title+"@example.test"
                owner=db.execute("SELECT id FROM auth_user WHERE username=%s AND email=%s AND NOT is_superuser AND NOT is_staff",(title,email)).fetchone()
                if owner:
                    for asset in db.execute("SELECT id,aws_media_key,is_published FROM content_videoasset WHERE submitted_by_id=%s",(owner[0],)).fetchall():
                        assert asset[1]==key and not asset[2] and ledger.get("submission") and str(asset[0])==ledger["submission"]
                        db.execute("DELETE FROM content_videoasset WHERE id=%s AND submitted_by_id=%s AND title=%s AND aws_media_key=%s AND NOT is_published",(asset[0],owner[0],title,key))
                    assert not db.execute("SELECT 1 FROM content_videoasset WHERE submitted_by_id=%s",(owner[0],)).fetchone()
                    db.execute("DELETE FROM auth_user_groups WHERE user_id=%s",(owner[0],))
                    db.execute("DELETE FROM auth_user WHERE id=%s AND username=%s AND email=%s",(owner[0],title,email))
                    print("PASS: matching unpublished fixture rows and disposable tutor removed.",flush=True)
    except Exception as exc:
        errors.append("DB:"+type(exc).__name__)
    if ledger.get("auth_id"):
        try:
            request(BASE+"/"+str(uuid.UUID(ledger["auth_id"])),auth_headers(config),"DELETE")
            print("PASS: disposable verified Auth identity removed.",flush=True)
        except Exception as exc:
            errors.append("Auth:"+type(exc).__name__)
    assert not errors, ", ".join(errors)
    journal.unlink()

def main():
    stage="exact stage and storage preflight"
    try:
        config=runtime()
        stage="check generated MP4 and stage bucket versioning"
        assert clip.is_file(), "generated MP4 is missing"
        assert s3.get_bucket_versioning(Bucket=bucket,ExpectedBucketOwner=ACCOUNT)["Status"]=="Enabled", "staging bucket versioning is not enabled"
        title="qa-browser-video-"+uuid.uuid4().hex
        email=title+"@example.test"
        password=secrets.token_urlsafe(36)
        ledger={"title":title,"sha":hashlib.sha256(clip.read_bytes()).hexdigest()}
        record(ledger)
        stage="create a dedicated approved staging test tutor"
        user=request(BASE,auth_headers(config),"POST",{"email":email,"password":password,"email_confirm":True})
        ledger["auth_id"]=user["id"]
        record(ledger)
        with psycopg.connect(config["DATABASE_URL"],sslmode="require",autocommit=True,connect_timeout=10) as db:
            with db.transaction():
                owner_id,=db.execute("INSERT INTO auth_user (password,is_superuser,username,first_name,last_name,email,is_staff,is_active,date_joined) VALUES (%s,false,%s,'QA','Tutor',%s,false,true,now()) RETURNING id",("!",title,email)).fetchone()
                group,=db.execute("SELECT id FROM auth_group WHERE name='Tutors'").fetchone()
                db.execute("INSERT INTO auth_user_groups(user_id,group_id) VALUES (%s,%s)",(owner_id,group))
        stage="sign in using the real tutor dashboard"
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True,env={k:os.environ[k] for k in ("PATH","HOME","LANG","LC_ALL","TZ","TMPDIR") if k in os.environ})
            page=browser.new_page(viewport={"width":390,"height":844},timezone_id="Africa/Johannesburg",locale="en-ZA")
            page.set_default_timeout(22000)
            assert page.goto(ORIGIN+"/tutor/login",wait_until="domcontentloaded").status==200
            page.locator('input[name="email"]').fill(email)
            page.locator('input[name="password"]').fill(password)
            page.get_by_role("button",name="Sign in to tutor dashboard").click()
            page.wait_for_url(ORIGIN+"/tutor/dashboard",timeout=45000)
            assert urlsplit(page.url).netloc==urlsplit(ORIGIN).netloc
            expected_hostname=f"{bucket}.s3.eu-north-1.amazonaws.com"
            approved={}
            failure=[]
            def gated_start(route):
                method=route.request.method
                if method!="POST":
                    route.continue_()
                    return
                action=route.request.post_data_json.get("action")
                upstream=route.fetch(max_redirects=0,timeout=20_000)
                print(f"Dashboard video API {action}: HTTP {upstream.status}",flush=True)
                if action=="start" and upstream.status in (200,201):
                    try:
                        data=upstream.json()
                        endpoint=urlsplit(data["url"])
                        key=unquote(endpoint.path.lstrip("/"))
                        assert endpoint.scheme=="https" and endpoint.hostname==expected_hostname
                        assert re.fullmatch(r"academy-media/videos/[a-f0-9-]{32,36}\.mp4",key)
                        try:
                            s3.head_object(Bucket=bucket,Key=key,ExpectedBucketOwner=ACCOUNT)
                        except ClientError as exc:
                            assert exc.response["Error"]["Code"] in ("404","NotFound","NoSuchKey")
                        else:
                            raise AssertionError("Generated object key was not empty")
                        ledger.update(s3_key=key,submission=str(uuid.UUID(str(data["submission"]))))
                        record(ledger)
                        approved["key"]=key
                        print("Browser ticket verified and exact S3 cleanup key journaled.",flush=True)
                    except Exception as exc:
                        print("Start safety gate failed ("+type(exc).__name__+").",flush=True)
                        failure.append(type(exc).__name__)
                        route.abort()
                        return
                route.fulfill(response=upstream)
            def deny_untracked(route):
                url=urlsplit(route.request.url)
                if route.request.method=="PUT":
                    if url.hostname!=expected_hostname or unquote(url.path.lstrip("/"))!=approved.get("key"):
                        print("Blocked untracked browser PUT.",flush=True)
                        route.abort()
                        return
                    print("Browser issued PUT for exact journaled private fixture.",flush=True)
                route.continue_()
            def s3_response(response):
                if urlsplit(response.url).hostname==expected_hostname and response.request.method in ("PUT","OPTIONS"):
                    print(f"S3 browser {response.request.method}: HTTP {response.status}",flush=True)
            def failed(req):
                if urlsplit(req.url).hostname==expected_hostname and req.method in ("PUT","OPTIONS"):
                    print(f"S3 browser {req.method} had a network failure (no response).",flush=True)
            page.on("response",s3_response)
            page.on("requestfailed",failed)
            page.route("**/*",deny_untracked)
            page.route(ORIGIN+"/api/tutor-videos",gated_start)
            page.on("console",lambda msg: print("Browser reported a CORS error.",flush=True) if msg.type=="error" and "cors" in msg.text.lower() else None)
            form=page.locator("#lesson-videos")
            form.get_by_label("Lesson title").fill(title)
            form.get_by_label("Upload destination").select_option("s3")
            form.get_by_label("Video file").set_input_files(clip)
            stage="browser XHR CORS upload and Django finalize"
            form.get_by_role("button",name="Upload for review").click()
            page.wait_for_function("""() => !!document.querySelector("#lesson-videos [role=alert]") || [...document.querySelectorAll("#lesson-videos [role=status]")].some(node => node.textContent.includes("Lesson video submitted for review."))""")
            alert=form.get_by_role("alert")
            if alert.count():
                shown=alert.text_content().strip()
                known={"Submit the upload from the Amaris tutor dashboard.","AWS S3 rejected the upload. Try again.","The connection to AWS S3 was interrupted.","The upload provider is temporarily unavailable.","The video could not be submitted.","Too many upload attempts. Please wait and try again."}
                assert False, shown if shown in known else "Dashboard returned an upload error"
            assert approved.get("key") and not failure
            form.get_by_text("Awaiting review",exact=True).wait_for()
            page.reload(wait_until="domcontentloaded")
            form.get_by_text(title+" · Private AWS S3",exact=True).wait_for()
            browser.close()
        stage="exact S3 bytes and same unpublished Django record"
        with psycopg.connect(config["DATABASE_URL"],sslmode="require",autocommit=True,connect_timeout=10) as db:
            row=db.execute("SELECT id,aws_media_key,is_published FROM content_videoasset WHERE title=%s AND submitted_by_id=%s",(title,owner_id)).fetchone()
            assert row and str(row[0])==ledger["submission"] and row[1]==ledger["s3_key"] and not row[2]
        obj=s3.get_object(Bucket=bucket,Key=ledger["s3_key"],ExpectedBucketOwner=ACCOUNT)
        assert obj["ContentType"]=="video/mp4" and hashlib.sha256(obj["Body"].read(20000)).hexdigest()==ledger["sha"]
        runtime()
        print("PASS: real mobile-width Chromium signed in as an approved disposable tutor, uploaded to private AWS S3 through the dashboard browser, finalized in Django, saw Awaiting review after reload, and verified exact unpublished database and S3 bytes.",flush=True)
    except Exception as exc:
        safe = f": {exc}" if type(exc) is AssertionError and str(exc) else ""
        print(f"BLOCK: {stage} ({type(exc).__name__}{safe}); diagnostics omit credentials and signed URLs.",flush=True)
        raise SystemExit(1) from None

if __name__=="__main__":
    if __import__("sys").argv[1:]==["cleanup"]:
        try:
            cleanup()
        except Exception as exc:
            print("BLOCK: disposable browser fixture cleanup needs verification ("+type(exc).__name__+").",flush=True)
            raise SystemExit(1) from None
    else:
        main()
