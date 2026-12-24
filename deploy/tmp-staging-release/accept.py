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


def until(label, ok, tries=16):
    for _ in range(tries):
        now = inside("status")
        if ok(now):
            break
        time.sleep(12)
    print(label, time.strftime("%H:%M:%S"), json.dumps(now), flush=True)
    if not ok(now):
        raise SystemExit("FAILED " + label)


try:
    start = inside("setup")
    (what, (url, fields)), = start.pop("forms").items()
    print("BOOKING", json.dumps(start), flush=True)
    assert start["wrong_links_refused"] == [400, 400, 400] and start["accepted"] == 200 and start["before_payment"] == [""]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        pay(browser.new_context(ignore_https_errors=True).new_page(), what, url, fields)
        browser.close()
    until("AFTER PAYMENT", lambda n: n["status"] == "confirmed" and all(n["confirmed_mails"]) and n["link_emailed"] == "first"
          and n["link_on_dashboard"] == ["first"] and n["link_on_booking_page"] == "first" and n["other_student_sees"] == [])
    print("CHANGE", inside("change"), flush=True)
    until("AFTER CHANGE", lambda n: n["link_emailed"] == "second" and n["link_on_dashboard"] == ["second"])
    print("ZOOM_LINKS_WORK", flush=True)
finally:
    print("CLOSED", inside("finish"), flush=True)
