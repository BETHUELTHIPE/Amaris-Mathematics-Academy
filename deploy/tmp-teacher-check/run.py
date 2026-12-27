"""TEMPORARY: sends inside.py to a running staging backend. Prints yes/no results and counts only."""

import base64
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


def inside(mode, tag, password="-"):
    command = (
        f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i -e CHECK={mode}:{tag}:{password} {box['runtimeId']} python - 2>&1"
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


def browser(tag, password):
    with sync_playwright() as driver:
        page = driver.chromium.launch().new_page(viewport={"width": 390, "height": 844})
        page.on("pageerror", lambda e: print("pageerror:", str(e)[:200], flush=True))
        page.goto(f"{SITE}/teachers")
        page.locator("main").get_by_role("link", name="Register as a teacher").click()
        expect(page.get_by_role("heading", name="Create your teacher account")).to_be_visible()
        page.wait_for_timeout(2000)
        page.locator('[name="institution"]').press_sequentially("Pretoria Boys", delay=60)
        page.locator('li[role="option"]').first.click()
        expect(page.get_by_text("Chosen:")).to_be_visible()
        page.locator('[value="caps:Grade 11"]').check()
        page.locator('[name="teachingSubject"][value="Mathematics"]').check()
        print("browser: the form finds a school and takes grades and subjects", flush=True)
        page.goto(f"{SITE}/login")
        page.wait_for_timeout(2000)
        page.locator('[name="email"]').first.fill(f"teacher-{tag}@example.test")
        page.locator('[name="password"]').fill(password)
        page.locator('form:has([name="password"]) button[type="submit"]').first.click()
        page.wait_for_url("**/dashboard**", timeout=30000)
        expect(page.get_by_text("Teacher workspace", exact=True)).to_be_visible()
        expect(page.get_by_text("Mathematics, Accounting at Check High School")).to_be_visible()
        page.get_by_role("button", name="NC(V) · NCV Level 3").click()
        expect(page.get_by_text("You are preparing for NC(V) · NCV Level 3.")).to_be_visible(timeout=15000)
        print("browser: signed in, sees the classes and changed class", flush=True)
        for path in ("library", "exam-papers", "ai-math-tutor", "learning-profile", "account"):
            assert page.goto(f"{SITE}/dashboard/{path}").status == 200, path
            expect(page.get_by_text("Teacher workspace", exact=True)).to_be_visible()
        for path in ("request-a-video", "book-online-live-class"):
            assert page.goto(f"{SITE}/{path}").status == 200, path
        print("browser: every teacher page opens", flush=True)


good = inside("check", secrets.token_hex(4))
tag, password = secrets.token_hex(4), "Aa1-" + secrets.token_hex(12)
try:
    good = inside("open", tag, password) and good
    try:
        browser(tag, password)
    except Exception as error:
        print("browser failed:", type(error).__name__, str(error)[:700].replace(password, "PASSWORD"), flush=True)
        good = False
finally:
    good = inside("clean", tag) and good
assert good, "a check failed"
