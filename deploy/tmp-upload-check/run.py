"""TEMPORARY: sends inside.py to a running staging backend. Prints yes/no results and counts only."""

import base64
import hashlib
import json
import re
import secrets
import time
from pathlib import Path

import boto3
from playwright.sync_api import expect, sync_playwright

C, S = "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm = (boto3.client(n, region_name="eu-north-1") for n in ("ecs", "ssm"))
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
hosts = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])
host = hosts["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(Path(__file__).with_name("inside.py").read_bytes()).decode()
SITE = "https://16.171.164.5"


def inside(mode, tag, digest="-"):
    command = (
        f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i -e CHECK={mode}:{tag}:{digest} {box['runtimeId']} python - 2>&1"
        " | grep -E '^(CHECK|[A-Za-z.]*(Error|DoesNotExist|Exit))'"
    )
    sent = ssm.send_command(
        InstanceIds=[host],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": [command], "executionTimeout": ["90"]},
    )["Command"]["CommandId"]
    for _ in range(45):
        time.sleep(2)
        try:
            reply = ssm.get_command_invocation(CommandId=sent, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if reply["Status"] not in ("Pending", "InProgress", "Delayed"):
            break
    line = reply["StandardOutputContent"].strip()
    if not line.startswith("CHECK "):
        raise SystemExit(f"{mode} failed: " + (re.match(r"[A-Za-z.]*", line).group() or reply["Status"]))
    result = json.loads(line[6:])
    print(mode, json.dumps(result, indent=1), flush=True)
    return bool(result) and all(result.values())


def browser(token):
    password = "Aa1!" + secrets.token_hex(12)
    with sync_playwright() as driver:
        page = driver.chromium.launch().new_page(viewport={"width": 390, "height": 844})
        page.goto(f"{SITE}/welcome/{'x' * 43}")
        expect(page.get_by_role("heading", name="This link does not work any more")).to_be_visible()
        page.goto(f"{SITE}/welcome/{token}")
        expect(page.get_by_role("heading", name="Welcome, Sam")).to_be_visible()
        page.get_by_label("Choose a password").fill(password)
        page.get_by_label("Type the password again").fill(password)
        page.locator('[name="terms"]').check()
        page.get_by_role("button", name="Open my account").click()
        page.wait_for_url("**/account/complete-profile**", timeout=30000)
        expect(page.get_by_role("heading", name="Complete your registration")).to_be_visible()
        print("browser: the learner chose a password and is signed in", flush=True)


good = inside("check", secrets.token_hex(4))
tag, token = secrets.token_hex(4), secrets.token_urlsafe(32)
try:
    good = inside("open", tag, hashlib.sha256(token.encode()).hexdigest()) and good
    try:
        browser(token)
    except Exception as error:
        print("browser failed:", type(error).__name__, flush=True)
        good = False
finally:
    good = inside("clean", tag) and good
assert good, "a check failed"
