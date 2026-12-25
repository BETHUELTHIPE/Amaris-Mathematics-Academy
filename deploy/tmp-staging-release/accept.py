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
assert box["imageDigest"] == os.environ["NEW_BACKEND"], "staging is not running this release"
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


def pay(page, what, url, fields, cancel=False):
    assert url == "https://sandbox.payfast.co.za/eng/process", "not the sandbox"
    page.goto("about:blank")
    page.evaluate("""([u, f]) => { const x = document.createElement('form'); x.method = 'post'; x.action = u;
        for (const [k, v] of Object.entries(f)) { const i = document.createElement('input'); i.type = 'hidden'; i.name = k; i.value = v; x.append(i); }
        document.body.append(x); x.submit(); }""", [url, fields])
    page.wait_for_url(re.compile("payfast"), timeout=60000, wait_until="domcontentloaded")
    page.wait_for_timeout(5000)
    if cancel:
        link = page.locator("a, button").filter(has_text=re.compile(r"cancel|return to|back to", re.I)).first
        if link.count():
            link.click(timeout=15000)
            page.wait_for_timeout(7000)
        print("SANDBOX", what, "ended on", "the PayFast page" if "payfast" in re.sub(r"^https?://([^/]+).*", r"\1", page.url) else "our website", flush=True)
        return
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


try:
    start = inside("setup")
    forms = start.pop("forms")
    print("SETUP", start, "checkouts created:", sorted(forms), flush=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        assert sorted(forms) == ["course", "live class", "video request"], "a checkout is missing"
        for what in ("course", "live class", "video request"):
            url, fields = forms[what]
            page = browser.new_context(ignore_https_errors=True).new_page()
            try:
                pay(page, what, url, fields)
            except Exception as exc:
                print("SANDBOX", what, "stopped:", type(exc).__name__, flush=True)
        browser.close()
    done = lambda n: (n["live class"]["status"] == "confirmed" and all(n["live class"].values()) and n.get("course", {}).get("status") == "paid" and n["course"]["enrolled"]
                      and n["course"]["mail"] and all(m == "sent" for m in n["course"]["mail"]) and n["video request"]["status"] == "queued" and n["video request"]["confirmation_sent_at"])
    last = None
    for _ in range(25):
        now = inside("status")
        if now != last:
            print(time.strftime("%H:%M:%S"), "STATUS", json.dumps(now), flush=True)
            last = now
        if done(now):
            break
        time.sleep(12)
    after = inside("after")
    print("AFTER", json.dumps(after), flush=True)
    assert done(now), "a payment or its emails did not finish"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        pay(browser.new_context(ignore_https_errors=True).new_page(), "second payment for the class", *forms["live class"])
        browser.close()

    def wait_for(label, ok):
        last = None
        for _ in range(20):
            state = inside("alerts")
            if state != last:
                print(time.strftime("%H:%M:%S"), label, json.dumps(state), flush=True)
                last = state
            if ok(state):
                return state
            time.sleep(12)
        raise AssertionError(label)

    wait_for("PAID_TWICE", lambda s: ["You paid twice", True, 1] in s["alerts"])
    refund = inside("refund")
    print("REFUND", json.dumps(refund), flush=True)
    assert refund["class_after_extra_refund"] == "confirmed" and refund["second_try_refused"] == [True] * 4, "refund rules"
    final = wait_for("REFUNDED", lambda s: s["alerts"].count(["We refunded you", True, 1]) == 4)
    assert len(final["alerts"]) == 5 and final["on_website"] == ["We refunded you", "You paid twice"], "an alert is missing or repeated"
    assert final["class"][0] == final["video"][0] == "cancelled" and final["class"][1] and final["video"][1], "class or video"
    assert final["course"][0] == "refunded" and final["course"][1] and final["course"][2] == "cancelled", "course"
    assert all(label == "Refunded" for _, label, _ in final["orders"]), "order history"
    import ssl, urllib.error, urllib.parse, urllib.request
    made_up = urllib.parse.urlencode({"m_payment_id": "PF-made-up", "pf_payment_id": "1", "payment_status": "CANCELLED"}).encode()
    try:
        forged = urllib.request.urlopen("https://16.171.164.5/api/v1/payfast/itn/", made_up, timeout=20, context=ssl._create_unverified_context()).status
    except urllib.error.HTTPError as exc:
        forged = exc.code
    print("MADE_UP_NOTIFICATION", forged, flush=True)
    assert done(now), "a payment or its emails did not finish"
    assert after["class_page"] == "confirmed" and after["video_page"] == "queued" and after["pay_again_refused"] == [400, 400] and after["invoice_pdf"], "after paying"
    assert len(after["notifications"]) == 3 and all(n == ["COMPLETE", "processed", ""] for n in after["notifications"]), "notifications"
    assert forged == 403, "made-up notification"
    print("REFUNDS_WORK", flush=True)
finally:
    print("CLOSED", inside("finish"), flush=True)
