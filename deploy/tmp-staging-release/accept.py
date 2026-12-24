"""TEMPORARY: build a whole course in the staging admin with a browser, look at it as a paid student, then remove it."""
import base64, json, os, re, subprocess, time, urllib.request
from playwright.sync_api import sync_playwright

LOCAL = os.environ.get("LOCAL")
SITE = LOCAL or "https://16.171.164.5"
RUN = (os.environ.get("GITHUB_RUN_ID", "1") [-6:]) + os.environ.get("GITHUB_RUN_ATTEMPT", str(os.getpid()))
TITLE = "TEST course " + RUN
here = os.path.dirname(os.path.abspath(__file__))
if not LOCAL:
    import boto3
    R, C, S = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless"
    ecs, ssm, s3 = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "s3"))
    svc = ecs.describe_services(cluster=C, services=[S])["services"][0]
    spec = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
    env = {e["name"]: e["value"] for c in spec["containerDefinitions"] if c["name"] == "backend" for e in c["environment"]}
    print("VERSION", svc["taskDefinition"].split(":")[-1], flush=True)
    task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
    box = next(c for c in task["containers"] if c["name"] == "backend")
    host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
    code = base64.b64encode(open(here + "/accept_inside.py", "rb").read()).decode()


def inside(mode, extra=""):
    if LOCAL:
        text = subprocess.run(["python", "-", mode, RUN, extra], stdin=open(here + "/accept_inside.py"), capture_output=True, text=True)
        line = next((x for x in text.stdout.splitlines() if x.startswith("ACCEPT ")), text.stderr[-1500:])
    else:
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
        raise SystemExit(f"INSIDE {mode} failed: " + (line if LOCAL else line.split(":")[0][:80]))
    return json.loads(line[7:])


subprocess.run("ffmpeg -loglevel error -y -f lavfi -i testsrc=d=2:s=320x180 -pix_fmt yuv420p -movflags +faststart /tmp/lesson.mp4", shell=True, check=True)
video = open("/tmp/lesson.mp4", "rb").read()
pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"
session = inside("setup")["session"]
if not LOCAL:
    print("::add-mask::" + session, flush=True)
ok = {}
try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(ignore_https_errors=True, viewport={"width": 1366, "height": 900})
        context.add_cookies([{"name": "sessionid", "value": session, "url": SITE, "httpOnly": True, "secure": not LOCAL}])
        page = context.new_page()
        page.set_default_timeout(30000)
        tab = lambda text: (page.locator(".nav-tabs a", has_text=text).click(), page.wait_for_timeout(400))
        save = lambda: (page.locator("[name=_continue]").first.click(), page.wait_for_load_state(), page.wait_for_timeout(600))
        page.goto(SITE + "/admin/")
        page.get_by_role("link", name="Add a course", exact=True).click()
        page.click("#add_id_category")
        page.wait_for_timeout(2500)
        popup = next(f for f in page.frames if "coursecategory" in f.url)
        popup.fill("#id_name", TITLE + " category")
        popup.locator("[name=_save]").first.click()
        page.wait_for_function("document.querySelector('#id_category').value")
        page.fill("#id_title", TITLE); page.fill("#id_short_description", "Release test"); page.fill("#id_description", "Release test")
        page.locator("#id_title").press("Tab")
        tab("Academic")
        page.select_option("#id_curriculum", "CAPS", force=True); page.select_option("#id_academic_level", "Grade 11", force=True)
        page.fill("#id_outcomes", "Solve equations\nDraw graphs")
        tab("Price"); page.fill("#id_price", "950")
        tab("Publishing"); page.select_option("#id_status", "published", force=True)
        tab("Course modules")
        for n in range(2):
            page.get_by_text("Add another Course module").click(); page.fill(f"#id_modules-{n}-title", f"Week {n + 1}")
        tab("Course files")
        page.get_by_text("Add another Course file").click()
        page.fill("#id_resources-0-title", "Worksheet"); page.select_option("#id_resources-0-resource_type", "worksheet", force=True)
        page.set_input_files("#id_resources-0-file", {"name": "work.pdf", "mimeType": "application/pdf", "buffer": pdf})
        if not LOCAL:
            page.wait_for_function("() => /is uploaded/.test([...document.querySelectorAll('[data-direct-upload-status]')].map(x => x.textContent).join())", timeout=90000)
        save()
        ok["course saved"] = "/change/" in page.url
        if not ok["course saved"]:
            print("ERRORS", page.locator(".errorlist").all_inner_texts(), flush=True)
        # The video goes from this page's browser straight to private storage, as the upload box sends it.
        if not LOCAL:
            up = inside("video", str(len(video)))
            for secret in (up["url"], up["ticket"]):
                print("::add-mask::" + secret, flush=True)
            sent = page.evaluate("async ([url, headers, data]) => (await fetch(url, {method: 'PUT', headers, body: new Blob([Uint8Array.from(atob(data), c => c.charCodeAt(0))])})).status", [up["url"], up["headers"], base64.b64encode(video).decode()])
            ok["video uploaded"] = sent == 200 and inside("video-save", up["ticket"])["saved"]
        tab("Course modules")
        page.get_by_role("link", name="Add lessons").first.click()
        page.wait_for_load_state(); page.wait_for_timeout(600)
        for n in range(2):
            page.get_by_text("Add another Lesson").click(); page.fill(f"#id_lessons-{n}-title", "Introduction")
        if not LOCAL:
            page.locator("#lessons-0 .select2-selection").first.click()
            page.locator(".select2-search__field").last.fill(TITLE)
            page.locator(".select2-results__option", has_text=TITLE).first.click()
        save()
        ok["lessons saved"] = page.get_by_role("link", name="Open lesson").count() == 2
        browser.close()
    # The list keeps its answer for a minute.
    found = False
    for _ in range(12):
        import ssl
        ctx = ssl._create_unverified_context()
        with urllib.request.urlopen(urllib.request.Request(SITE + "/api/v1/courses/?page_size=100"), timeout=20, context=ctx) as r:
            found = any(x["title"] == TITLE and x["lesson_count"] == 2 for x in json.load(r)["results"])
        if found:
            break
        time.sleep(10)
    ok["listed with 2 lessons"] = found
    seen = inside("student")
    ok["closed before paying"] = seen["before_paying"] == 404
    ok["student sees lessons"] = seen["lessons"] == ["Introduction", "Introduction"]
    ok["student sees file"] = seen["files"] == ["Worksheet"]
    if LOCAL:
        ok["file opens"] = seen["file"][0] == 200
    else:
        ok["file opens"] = seen["file"][0] == 302 and urllib.request.urlopen(seen["file"][1], timeout=20).read() == pdf
        ok["video plays"] = urllib.request.urlopen(seen["video"], timeout=20).read() == video
finally:
    done, gone = inside("finish", session), 0
    if not LOCAL:
        for key in done["keys"]:
            assert key.startswith(("academy-media/uploads/v1/admin-resource/", "academy-media/videos/")), "unexpected file"
            found = s3.list_object_versions(Bucket=env["ACADEMY_MEDIA_BUCKET"], Prefix=key)
            for v in found.get("Versions", []) + found.get("DeleteMarkers", []):
                s3.delete_object(Bucket=env["ACADEMY_MEDIA_BUCKET"], Key=key, VersionId=v["VersionId"]); gone += 1
    print("CHECKS", ok, "REMOVED stored files", gone, "records left", done["left"], flush=True)
assert all(ok.values()) and done["left"] == 0
print("COURSE_BUILD_OK")
