"""TEMPORARY: sandbox payments, booking and email checks on staging. Prints outcomes only, never addresses or keys."""
import base64, json, os, re, time
import boto3
from playwright.sync_api import sync_playwright

REGION, C, S = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm = (boto3.client(n, region_name=REGION) for n in ("ecs", "ssm"))
RUN = os.environ["GITHUB_RUN_ID"][-6:]
svc = ecs.describe_services(cluster=C, services=[S])["services"][0]
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
assert svc["taskDefinition"].endswith(":" + os.environ["WEB_VERSION"]), "staging is not running this release"
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(open("deploy/tmp-staging-release/accept_inside.py", "rb").read()).decode()


def inside(mode):
    cmd = f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i {box['runtimeId']} python - {mode} {RUN} 2>&1 | grep -E '^(ACCEPT|FAILED|[A-Za-z.]*Error)'"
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
        print("INSIDE", mode, r["Status"], re.sub(r"[\w.+-]+@[\w.-]+", "EMAIL", line)[:400])
        raise SystemExit(1)
    return json.loads(line[7:])


def pay(page, what, url, fields):
    assert url == "https://sandbox.payfast.co.za/eng/process", "not the sandbox"
    page.goto("about:blank")
    page.evaluate("""([u, f]) => { const x = document.createElement('form'); x.method = 'post'; x.action = u;
        for (const [k, v] of Object.entries(f)) { const i = document.createElement('input'); i.type = 'hidden'; i.name = k; i.value = v; x.append(i); }
        document.body.append(x); x.submit(); }""", [url, fields])
    page.wait_for_url(re.compile("payfast"), timeout=60000, wait_until="domcontentloaded")
    page.wait_for_timeout(5000)
    for step in range(8):
        if "payfast" not in page.url:
            break
        done = page.get_by_text(re.compile(r"(payment (was |is )?(successful|complete)|your payment was)", re.I)).count()
        if done:
            break
        button = page.locator("button, input[type=submit], a").filter(has_text=re.compile(r"complete payment|pay now|pay with wallet|wallet", re.I)).first
        if not button.count():
            button = page.locator("input[type=submit][value*='omplete'], #pay-with-wallet, button[type=submit]").first
        if not button.count():
            page.wait_for_timeout(5000)
            continue
        print("SANDBOX", what, "step", step, "button:", (button.inner_text() or button.get_attribute("value") or "")[:40].strip(), flush=True)
        button.click(timeout=15000)
        page.wait_for_timeout(7000)
    words = re.sub(r"[\w.+-]+@[\w.-]+", "EMAIL", page.locator("body").inner_text(timeout=10000))
    print("SANDBOX", what, "page says:", " | ".join(words.split("\n"))[:300], flush=True)
    host_ = re.sub(r"^https?://([^/]+).*", r"\1", page.url)
    print("SANDBOX", what, "ended on", "the PayFast page" if "payfast" in host_ else "our website", flush=True)
    page.screenshot(path=f"/tmp/shots/{what.replace(' ', '-')}.png", full_page=True, timeout=15000)


os.makedirs("/tmp/shots", exist_ok=True)
admins = inside("admins")
print("ADMINS", admins, flush=True)
if not admins["ready"]:
    raise SystemExit("Stopped before the test: check who the super admins are")
names = {e["name"]: e["value"] for c in ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]["containerDefinitions"] if c["name"] == "backend" for e in c.get("environment", [])}
bucket = names.get("AMARIS_BOOKING_EMAIL_S3_BUCKET") or names["AMARIS_TUTOR_PERSONNEL_S3_BUCKET"]
s3 = boto3.client("s3", region_name=REGION)
print("BUCKET private:", all(s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"].values()), "versioning:", s3.get_bucket_versioning(Bucket=bucket).get("Status"), flush=True)

try:
    print("BOOKING", json.dumps(inside("setup"), indent=1), flush=True)

    def until(label, ok, tries=16):
        for _ in range(tries):
            now = inside("status")
            if ok(now):
                break
            time.sleep(12)
        print(label, time.strftime("%H:%M:%S"), json.dumps(now), flush=True)

    until("TUTOR EMAILS", lambda n: all(n[k]["tutor_told"] for k in "acd"))
    answer = inside("answer")
    forms = answer.pop("forms")
    print("ANSWER", answer, flush=True)
    until("STUDENT EMAILS", lambda n: n["a"]["student_told"] and n["c"]["student_told"])
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for what, (url, fields) in forms.items():
            page = browser.new_context(ignore_https_errors=True).new_page()
            try:
                pay(page, what, url, fields)
            except Exception as exc:
                print("SANDBOX", what, "stopped:", type(exc).__name__, flush=True)
        page = browser.new_context(ignore_https_errors=True).new_page()
        reply = page.goto("https://16.171.164.5/book-online-live-class", timeout=60000)
        words = page.locator("body").inner_text()
        print("PUBLIC PAGE", reply.status, "old message gone:", "No open tutor slot currently matches" not in words, flush=True)
        browser.close()
    until("AFTER PAYMENT", lambda n: n["a"]["status"] == "confirmed" and all(n["a"]["confirmed_mails"]) and n["a"]["invoice"])
    until("SUPER ADMIN EMAILS", lambda n: len(n.get("super_admin_emails", {})) == 6 and all(e["s3"] for e in n["super_admin_emails"].values()), 32)
finally:
    print("CLOSED", inside("finish"), flush=True)
