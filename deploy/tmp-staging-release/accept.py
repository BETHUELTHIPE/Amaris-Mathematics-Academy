"""TEMPORARY: send a class video from the staging website's own address straight to S3, check who can watch it, then remove every trace."""
import base64, hashlib, json, os, time, urllib.error, urllib.request
import boto3
from playwright.sync_api import sync_playwright

R, C, S, SITE = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless", "https://16.171.164.5"
BUCKET = "amaris-staging-class-recordings-110156539003"
ecs, ssm, s3 = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "s3"))
RUN = os.environ["GITHUB_RUN_ID"][-6:] + os.environ["GITHUB_RUN_ATTEMPT"]
svc = ecs.describe_services(cluster=C, services=[S])["services"][0]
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


def fetch(url, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


path, size = "/tmp/class.mp4", 300 * 1024**2
with open(path, "wb") as f:
    for _ in range(300):
        f.write(os.urandom(1024**2))
want = hashlib.sha256(open(path, "rb").read()).hexdigest()
results, key = {}, None
try:
    inside("setup")
    for _ in range(26):  # The worker looks every five minutes for classes that ended without a video.
        if inside("status")["reminders"]:
            break
        time.sleep(12)
    results["tutor emailed a reminder to upload"] = inside("status")["reminders"] == 1
    start = inside("begin", str(size))
    key, pk = start["key"], start["id"]
    results["tutor may start an upload"] = start["code"] == 201
    results["not published before the video arrives"] = inside("early", str(pk))["code"] == 400
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(ignore_https_errors=True).new_page()
        page.goto(SITE + "/login", timeout=60000)
        page.evaluate("() => { const i = document.createElement('input'); i.type = 'file'; i.id = 'probe-file'; document.body.append(i); }")
        page.set_input_files("#probe-file", path)
        begin = time.monotonic()
        sent = page.evaluate("""async ([url, headers]) => { try { return (await fetch(url, { method: 'PUT', headers, body: document.querySelector('#probe-file').files[0] })).status; } catch (e) { return String(e); } }""", [start["url"], start["headers"]])
        print("UPLOAD 300 MB", sent if isinstance(sent, int) else "blocked", round(time.monotonic() - begin), "seconds", flush=True)
        results["browser on the website sent the video to S3"] = sent == 200
        r = page.request.get(f"{SITE}/api/class-recordings/LCB-rectest{RUN}/{pk}", max_redirects=0)
        results["signed-out visitor cannot watch"] = r.status == 404
        browser.close()
    done = inside("finish_upload", str(pk))
    results["video published"] = done["code"] == 200
    results["student and tutor may watch, another student may not"] = (done["student"], done["tutor"], done["other"]) == (200, 200, 404)
    got = fetch(done["url"])
    results["student's link plays the same video"] = got[0] == 200 and hashlib.sha256(got[1]).hexdigest() == want
    results["private without the link"] = fetch(done["url"].split("?")[0])[0] == 403
    head = s3.head_object(Bucket=BUCKET, Key=key)
    print("STORED", key.split("/")[0:3], head["ServerSideEncryption"], head.get("StorageClass"), "deleted by", head.get("Expiration", "")[:45], flush=True)
    results["encrypted, with a delete date"] = head["ServerSideEncryption"] == "AES256" and "delete-after-12-months" in head.get("Expiration", "")
finally:
    gone = inside("clean")
    for k in {*gone["keys"], "live-class-recordings/release-check/check.txt"}:
        assert k.startswith("live-class-recordings/")
        s3.delete_object(Bucket=BUCKET, Key=k)
    print("REMOVED test records left:", gone["left"], "files left:", s3.list_objects_v2(Bucket=BUCKET, Prefix="live-class-recordings/")["KeyCount"] - 1, flush=True)
    for name, ok in results.items():
        print("PASS" if ok else "FAIL", name, flush=True)
assert len(results) == 10 and all(results.values())
print("CLASS_RECORDINGS_OK")
