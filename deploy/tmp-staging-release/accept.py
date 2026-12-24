"""TEMPORARY: send a real 1 GB file through the staging admin Library page, check it, then remove every trace."""
import base64, hashlib, json, os, re, time
import boto3
from playwright.sync_api import sync_playwright

R, C, S, SITE = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless", "https://16.171.164.5"
ecs, ssm, s3 = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "s3"))
RUN = os.environ["GITHUB_RUN_ID"][-6:] + os.environ["GITHUB_RUN_ATTEMPT"]
svc = ecs.describe_services(cluster=C, services=[S])["services"][0]
spec = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
env = {e["name"]: e["value"] for c in spec["containerDefinitions"] if c["name"] == "backend" for e in c["environment"]}
assert env.get("AMARIS_DIRECT_UPLOADS_ENABLED") == "true", "staging is not running this release"
print("VERSION", svc["taskDefinition"].split(":")[-1], flush=True)
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(open("deploy/tmp-staging-release/accept_inside.py", "rb").read()).decode()


def inside(mode, extra=""):
    cmd = f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i {box['runtimeId']} python - {mode} {RUN} {extra} 2>&1 | grep -E '^(ACCEPT|[A-Za-z.]*Error)'"
    cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [cmd], "executionTimeout": ["90"]})["Command"]["CommandId"]
    for _ in range(30):
        time.sleep(3)
        try:
            r = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if r["Status"] not in ("Pending", "InProgress", "Delayed"):
            break
    line = r["StandardOutputContent"].strip()
    if not line.startswith("ACCEPT "):
        raise SystemExit(f"INSIDE {mode} {r['Status']} {line.split(':')[0][:80]}")
    return json.loads(line[7:])


digest, path = hashlib.sha256(), "/tmp/whole-book.pdf"
with open(path, "wb") as f:
    for n in range(128):
        block = (b"%PDF-1.7\n" if n == 0 else b"") + os.urandom(8 * 1024**2 - (9 if n == 0 else 0))
        digest.update(block); f.write(block)
size = os.path.getsize(path)
assert size == 1024**3
session = inside("setup")["session"]
print("::add-mask::" + session, flush=True)
try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(ignore_https_errors=True, viewport={"width": 1300, "height": 1000})
        context.add_cookies([{"name": "sessionid", "value": session, "url": SITE, "secure": True, "httpOnly": True}])
        page = context.new_page()
        page.goto(SITE + "/admin/content/libraryresource/add/", timeout=60000)
        page.wait_for_selector("[data-direct-upload]", state="attached", timeout=20000)
        page.fill("[name=title]", "TEST 1 GB upload")
        page.select_option("[name=resource_type]", "textbook", force=True)
        page.fill("[name=subject]", "Mathematics")
        page.select_option("[name=curriculum]", "caps", force=True)
        page.fill("[name=level]", "Grade 12")
        page.check("[name=sharing_permitted]", force=True)
        page.uncheck("[name=is_published]", force=True)
        start = time.monotonic()
        page.set_input_files("[name=file]", path)
        page.wait_for_function("() => !/^(Uploading|Checking|Up to)/.test(document.querySelector('[data-direct-upload-status]').textContent)", timeout=600000)
        print("UPLOAD", round(time.monotonic() - start), "seconds:", page.text_content("[data-direct-upload-status]"), flush=True)
        page.click("[name=_save]")
        page.wait_for_load_state()
        print("SAVED", "added successfully" in page.text_content("body"), flush=True)
        now = inside("status")
        row, = now["uploads"]; kept, = now["library"]
        print("CHECK same content", row["sha"] == digest.hexdigest(), "used", row["status"] == "claimed", "size", kept["size"] == size, "hidden from students", not kept["published"], "library points at it", kept["same_file"], flush=True)
        bucket = env["ACADEMY_MEDIA_BUCKET"]
        head = s3.head_object(Bucket=bucket, Key=row["key"])
        tags = s3.get_object_tagging(Bucket=bucket, Key=row["key"])["TagSet"]
        print("STORED", head["ContentLength"] == size, head["ServerSideEncryption"], "clean-up tag gone", not tags, flush=True)
        reply = context.request.get(f"{SITE}/admin/content/libraryresource/{kept['id']}/download/", max_redirects=0)
        where = reply.headers.get("location", "")
        print("DOWNLOAD", reply.status, "private signed link", "X-Amz-Signature" in where, "expires", re.findall(r"X-Amz-Expires=(\d+)", where), flush=True)
        browser.close()
    assert row["sha"] == digest.hexdigest() and row["status"] == "claimed" and kept["same_file"] and not tags
finally:
    done = inside("finish", session)
    bucket, gone = env["ACADEMY_MEDIA_BUCKET"], 0
    for key in done["keys"]:
        assert key.startswith("academy-media/uploads/v1/admin-library/")
        found = s3.list_object_versions(Bucket=bucket, Prefix=key)
        for v in found.get("Versions", []) + found.get("DeleteMarkers", []):
            s3.delete_object(Bucket=bucket, Key=key, VersionId=v["VersionId"]); gone += 1
    print("REMOVED library row", done["library_removed"], "account", done["account_removed"], "stored copies", gone, flush=True)
print("ONE_GB_UPLOAD_OK")
