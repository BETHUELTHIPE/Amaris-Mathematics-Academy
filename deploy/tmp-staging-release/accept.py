"""TEMPORARY: send a lesson video from the staging website's address to S3 and play it as the student who requested it. Leaves nothing behind."""
import base64, json, re, subprocess, time, urllib.error, urllib.request
import boto3
from playwright.sync_api import sync_playwright

R, C, S, SITE = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless", "https://16.171.164.5"
ecs, ssm, s3 = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "s3"))
svc = ecs.describe_services(cluster=C, services=[S])["services"][0]
print("VERSION", svc["taskDefinition"].split(":")[-1], flush=True)
spec = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
BUCKET = next(e["value"] for c in spec["containerDefinitions"] if c["name"] == "backend" for e in c["environment"] if e["name"] == "ACADEMY_MEDIA_BUCKET")
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(open("deploy/tmp-staging-release/accept_inside.py", "rb").read()).decode()


def inside(mode, extra):
    assert re.fullmatch(r"[A-Za-z0-9:_.=-]+", str(extra))
    cmd = f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i {box['runtimeId']} python - {mode} '{extra}' 2>&1 | grep -E '^(ACCEPT|[A-Za-z.]*Error)'"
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
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


path = "/tmp/check.mp4"
subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=1280x720:d=20", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", path], check=True)
body = open(path, "rb").read()
results, key = {}, None
try:
    start = inside("begin", len(body))
    key = urllib.request.urlparse(start["url"]).path.lstrip("/")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")  # Google's build can play H.264.
        page = browser.new_context(ignore_https_errors=True).new_page()
        page.goto(SITE + "/login", timeout=60000)
        page.evaluate("() => { const i = document.createElement('input'); i.type = 'file'; i.id = 'probe-file'; document.body.append(i); }")
        page.set_input_files("#probe-file", path)
        sent = page.evaluate("""async ([url, headers]) => { try { return (await fetch(url, { method: 'PUT', headers, body: document.querySelector('#probe-file').files[0] })).status; } catch (e) { return String(e); } }""", [start["url"], start["headers"]])
        results["browser on the website sent the video to S3"] = sent == 200
        done = inside("finish", start["ticket"])
        video = done["video"] or {}
        results["the student sees the S3 video on their request"] = done["mine"] == 200 and video.get("provider") == "s3" and bool(video.get("playback_url"))
        results["another student does not"] = done["other"] == 404
        results["test records removed"] = done["left"] == 0
        link = video["playback_url"]
        results["the link lasts four hours"] = "X-Amz-Expires=14400" in link
        results["the same video comes back"] = fetch(link) == (200, body)
        results["private without the link"] = fetch(link.split("?")[0])[0] == 403
        played = page.evaluate("""(url) => new Promise((done) => { const v = document.createElement('video'); v.muted = true; v.src = url; document.body.append(v);
            const stop = setTimeout(() => done('timeout ' + (v.error && v.error.code)), 20000);
            v.onloadedmetadata = () => { v.currentTime = 15; }; v.onseeked = () => { clearTimeout(stop); done('played ' + v.videoWidth + ' at ' + Math.round(v.currentTime)); }; v.onerror = () => { clearTimeout(stop); done('error ' + v.error.code); }; })""", link)
        print("PLAYER", played, flush=True)
        results["it plays and skips ahead in a browser on the website"] = played == "played 1280 at 15"
        browser.close()
finally:
    if key:
        assert re.fullmatch(r"academy-media/videos/[0-9a-f]{32}\.mp4", key)
        for v in s3.list_object_versions(Bucket=BUCKET, Prefix=key).get("Versions", []):
            if v["Key"] == key:
                s3.delete_object(Bucket=BUCKET, Key=key, VersionId=v["VersionId"])
        print("REMOVED test file, left:", s3.list_objects_v2(Bucket=BUCKET, Prefix=key)["KeyCount"], flush=True)
    for name, ok in results.items():
        print("PASS" if ok else "FAIL", name, flush=True)
assert len(results) == 8 and all(results.values())
print("REQUESTED_VIDEOS_OK")
