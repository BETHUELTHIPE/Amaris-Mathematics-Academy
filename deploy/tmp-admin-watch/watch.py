"""TEMPORARY: play a saved class video as a super admin on staging, then remove every trace."""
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
code = base64.b64encode(open("deploy/tmp-admin-watch/inside.py", "rb").read()).decode()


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


import subprocess
path = "/tmp/class.webm"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=15:duration=12", "-c:v", "libvpx", "-b:v", "500k", path], check=True)
size, results = os.path.getsize(path), {}
try:
    inside("setup")
    start = inside("begin", str(size))
    with urllib.request.urlopen(urllib.request.Request(start["url"], data=open(path, "rb").read(), method="PUT", headers=start["headers"]), timeout=60) as r:
        assert r.status == 200
    assert inside("finish_upload", str(start["id"]))["code"] == 200
    boss = inside("admin", str(start["id"]))
    print("::add-mask::" + boss["url"], flush=True)
    print("ADMIN PAGE", boss["where"], "menu name", boss["menu_name"], flush=True)
    results["super admin sees Class recordings in the menu"] = boss["menu"]
    results["super admin sees the video in the list"] = boss["listed"]
    results["Watch opens a private link"] = boss["code"] == 302 and "X-Amz-Signature" in boss["url"]
    results["staff without super admin rights are refused"] = boss["refused"]
    with sync_playwright() as p:
        page = p.chromium.launch().new_page()
        page.set_content("<video muted></video>")
        played = page.evaluate("""async (u) => { const v = document.querySelector('video'); v.src = u; try { await v.play(); } catch (e) { return [0, 0]; }
            await new Promise(r => setTimeout(r, 4000)); return [v.currentTime, v.videoWidth]; }""", boss["url"])
    print("PLAYED seconds", round(played[0], 1), "width", played[1], flush=True)
    results["the video plays"] = played[0] > 1 and played[1] == 640
finally:
    gone = inside("clean")
    for k in gone["keys"]:
        assert k.startswith("live-class-recordings/")
        s3.delete_object(Bucket=BUCKET, Key=k)
    print("REMOVED test records left:", gone["left"], "test files left:", s3.list_objects_v2(Bucket=BUCKET, Prefix=f"live-class-recordings/")["KeyCount"] - 1, flush=True)
    for name, ok in results.items():
        print("PASS" if ok else "FAIL", name, flush=True)
assert len(results) == 5 and all(results.values())
print("ADMIN_WATCH_OK")
