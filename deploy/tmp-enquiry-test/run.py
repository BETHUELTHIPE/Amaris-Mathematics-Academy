"""TEMPORARY: one test enquiry through the real staging form, to an alias of the academy's own mailbox."""
import base64, json, os, re, time
import boto3
from playwright.sync_api import sync_playwright
REGION, C, S = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm = (boto3.client(n, region_name=REGION) for n in ("ecs", "ssm"))
RUN = os.environ["GITHUB_RUN_ID"][-6:]
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
print("WEBSITE VERSION", task["taskDefinitionArn"].split(":")[-1])
box = next(c for c in task["containers"] if c["name"] == "backend")
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(open("deploy/tmp-enquiry-test/inside.py", "rb").read()).decode()

def inside(mode):
    cmd = f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i {box['runtimeId']} python - {mode} {RUN} 2>&1 | grep -E '^(ACCEPT|[A-Za-z.]*Error)'"
    cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [cmd], "executionTimeout": ["90"]})["Command"]["CommandId"]
    r = {}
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
        raise SystemExit("INSIDE " + mode + " " + re.sub(r"[\w.+-]+@[\w.-]+", "EMAIL", line)[:300])
    return json.loads(line[7:])

print("WHY", json.dumps(inside("why")), flush=True)
if os.environ.get("ONLY_LOOK"):
    raise SystemExit(0)
address = inside("address")["address"]
print("::add-mask::" + address)
with sync_playwright() as p:
    page = p.chromium.launch().new_context(ignore_https_errors=True).new_page()
    page.goto("https://16.171.164.5/contact?country=ZA&province=Gauteng&city=Pretoria", timeout=60000)
    page.wait_for_timeout(4000)
    page.locator("#fullName").fill("Test Client")
    page.locator("#email").fill(address)
    page.locator("#phone").fill("0710000000")
    page.locator("#enquiryType").select_option("payments")
    page.locator("#message").fill("This is a test. If I cannot attend my live class, can I get a refund, and how many days does it take?")
    page.locator("#consent").check()
    started = time.monotonic()
    page.get_by_role("button", name=re.compile("Send enquiry")).click()
    page.get_by_text("Enquiry received", exact=True).wait_for(timeout=40000)
    print("FORM", round(time.monotonic() - started, 1), "s:", page.locator("[role=status]").filter(has_text="Enquiry received").inner_text().replace("\n", " | ")[:500], flush=True)
sent = time.monotonic()
for _ in range(45):
    rows = inside("status")
    if rows and rows[0]["reply"] != "pending":  # the job runs every 30 seconds, and waits a few minutes between AI attempts
        break
    time.sleep(10)
print("REPLY after", round(time.monotonic() - sent), "s", json.dumps(rows, indent=1), flush=True)
print("CLOSED", [r["status"] for r in inside("finish")])
