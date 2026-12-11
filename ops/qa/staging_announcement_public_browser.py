import hashlib,json,os,re,secrets,shlex,sys,time
from pathlib import Path
from urllib.parse import urlsplit
import boto3,requests
from playwright.sync_api import sync_playwright
from traceback import extract_tb
sys.excepthook=lambda exc,value,trace: print(exc.__name__,[(x.name,x.lineno) for x in extract_tb(trace)],flush=True)

account="110156539003"; region="eu-north-1"; cluster="amaris-ecs-staging"
name="amaris-web-staging-stateless"; jobs="amaris-staging-singleton-jobs"
bucket=f"amaris-mathematics-academy-media-stage-{account}-{region}"; s3host=f"{bucket}.s3.{region}.amazonaws.com"
origin="https://16.171.164.5"; expected="sha256:734656cf08b0c1c6a08933c4fce68333570113583f9c2972587a1edd35d74903"
assert boto3.client("sts").get_caller_identity()["Account"]==account
e=boto3.client("ecs"); s=boto3.client("s3"); ssm=boto3.client("ssm")
assert not s.get_bucket_policy_status(Bucket=bucket)["PolicyStatus"]["IsPublic"]
assert all(s.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"].values())
assert s.get_bucket_versioning(Bucket=bucket)["Status"]=="Enabled"
web,worker=(lambda r: (r[name],r[jobs]))({x["serviceName"]:x for x in e.describe_services(cluster=cluster,services=[name,jobs])["services"]})
assert web["runningCount"]==web["desiredCount"]==2 and web["pendingCount"]==0
assert worker["runningCount"]==worker["desiredCount"]==1 and not worker["pendingCount"]
definition=e.describe_task_definition(taskDefinition=web["taskDefinition"])["taskDefinition"]
assert definition["family"]=="amaris-ecs-staging-alb-web" and definition["revision"]>44
rows=e.describe_tasks(cluster=cluster,tasks=e.list_tasks(cluster=cluster,serviceName=name,desiredStatus="RUNNING")["taskArns"])["tasks"]
if sealed := os.getenv("EXPECTED_STAGED_PUBLIC_FRONTEND"):
    assert re.fullmatch(r"sha256:[a-f0-9]{64}",sealed) and definition["revision"]>46
    assert all(next(c for c in x["containers"] if c["name"]=="frontend")["imageDigest"]==sealed for x in rows)
assert len(rows)==2 and all(x["healthStatus"]=="HEALTHY" and x["taskDefinitionArn"]==web["taskDefinition"] for x in rows)
assert all(next(c for c in x["containers"] if c["name"]=="backend")["imageDigest"]==expected for x in rows)
target=rows[0]
host=e.describe_container_instances(cluster=cluster,containerInstances=[target["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
cid=next(c["runtimeId"] for c in target["containers"] if c["name"]=="backend").split("/")[-1]
assert re.fullmatch(r"i-[0-9a-f]+",host) and re.fullmatch(r"[a-f0-9]{64}",cid)
run=secrets.token_hex(9)
title="QA private announcement upload "+run; description="Written text for staging QA "+run
program=Path(__file__).with_name("staging_announcement_public_fixture.py").read_text()

def invoke(mode):
    args=["timeout","--kill-after=3","62","docker","exec","-i",cid,"python","-c",program,run,mode]
    cmd=ssm.send_command(InstanceIds=[host],DocumentName="AWS-RunShellScript",
         Parameters={"commands":[shlex.join(args)],"executionTimeout":["70"]},TimeoutSeconds=85,
         Comment="Disposable Amaris stage announcement and public browser test")["Command"]["CommandId"]
    for _ in range(46):
        try: result=ssm.get_command_invocation(CommandId=cmd,InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            time.sleep(2); continue
        if result["Status"] not in ("Pending","InProgress","Delayed"):
            return result["Status"],result["StandardOutputContent"].splitlines()
        time.sleep(2)
    ssm.cancel_command(CommandId=cmd,InstanceIds=[host])
    raise RuntimeError("stage fixture timed out")

objects=[]
try:
    status,lines=invoke("publish")
    objects=[json.loads(x.split(" ",1)[1]) for x in lines if x.startswith("STAGING_FIXTURE_OBJECT ")]
    if status!="Success": print("Fixture result",status,[x for x in lines if re.fullmatch(r"\w+Error.*",x)],flush=True)
    assert status=="Success" and "FIXTURE_PUBLISHED_VIA_DJANGO_ADMIN" in lines
    assert len(objects)==3 and {x["kind"] for x in objects}=={"image","video","pdf"}
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        ctx=browser.new_context(ignore_https_errors=True,viewport={"width":390,"height":844})
        ctx.route("**/*",lambda route: route.continue_() if urlsplit(route.request.url).hostname in {"16.171.164.5",s3host} else route.abort())
        page=ctx.new_page()
        for n in range(25):
            response=page.goto(origin+"/announcements",wait_until="domcontentloaded")
            assert response and response.status==200
            try:
                page.get_by_text(title,exact=True).wait_for(state="visible",timeout=6000)
                break
            except Exception:
                pass
        else: raise RuntimeError("published stage announcement did not appear")
        assert page.get_by_text(description,exact=True).is_visible()
        image=page.get_by_role("img",name="QA sample image")
        image.scroll_into_view_if_needed()
        page.wait_for_function("v => v.complete && v.naturalWidth > 0",arg=image.element_handle(),timeout=9000)
        clip=page.locator('video[aria-label="QA sample video"]')
        clip.scroll_into_view_if_needed()
        clip.evaluate("v => {v.muted=true; v.play().catch(() => {});}")
        page.wait_for_function("v => v.currentTime>0",arg=clip.element_handle(),timeout=12000)
        assert page.get_by_role("link",name="View PDF: QA sample PDF",exact=False).count()==1
        for o in objects:
            reply=ctx.request.get(origin+f'/api/v1/marketing-media/{o["pk"]}/',max_redirects=0)
            assert reply.status==302 and "no-store" in reply.headers["cache-control"]
            signed=urlsplit(reply.headers["location"])
            assert signed.scheme=="https" and signed.netloc==s3host
            data=requests.get(signed.geturl(),timeout=9,allow_redirects=False)
            assert data.status_code==200 and hashlib.sha256(data.content).hexdigest()==o["sha256"]
            assert requests.get(signed._replace(query="").geturl(),timeout=8).status_code in (401,403)
            if o["kind"]=="video":
                ranged=requests.get(signed.geturl(),headers={"Range":"bytes=0-63"},timeout=9)
                assert ranged.status_code==206 and ranged.content==data.content[:64]
        browser.close()
    print("PASS_LIVE_STAGING_TEXT_IMAGE_VIDEO_PDF",flush=True)
finally:
    status,lines=invoke("cleanup")
    assert status=="Success" and "FIXTURE_DATABASE_CLEAN" in lines
    for o in objects:
        key,version=o["key"],o["version"]
        assert re.fullmatch(r"marketing/announcements/aws-v1/[a-f0-9]{32}\.(webm|png|pdf)",key)
        body=s.get_object(Bucket=bucket,Key=key,VersionId=version)["Body"].read(200000)
        assert hashlib.sha256(body).hexdigest()==o["sha256"]
        s.delete_object(Bucket=bucket,Key=key,VersionId=version)
        assert not any(v["VersionId"]==version for v in s.list_object_versions(Bucket=bucket,Prefix=key).get("Versions",[]))
    if objects:
        with sync_playwright() as p:
            client=p.request.new_context(ignore_https_errors=True)
            for o in objects:
                assert client.get(origin+f'/api/v1/marketing-media/{o["pk"]}/',max_redirects=0).status==404
        print("PASS_LIVE_STAGING_FIXTURE_CLEANUP",len(objects),flush=True)