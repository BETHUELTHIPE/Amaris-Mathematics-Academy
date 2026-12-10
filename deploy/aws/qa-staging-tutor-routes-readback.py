"""Read-only signed-in staging acceptance. No database/role writes or provider transactions."""
import json
import os
import re
from urllib.parse import urlsplit

import boto3
from playwright.sync_api import expect, sync_playwright

ORIGIN = "https://16.171.164.5"
CLUSTER = "amaris-ecs-staging"
FRONTEND = os.environ["EXPECTED_FRONTEND_DIGEST"]
BASELINE = {
    "backend": "sha256:1e0784e76c3414081278edb11b15a769a41f10851846ac626326eecf211640a1",
    "cms": "sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3",
}
WORKER = "sha256:8a02f416195ae50d96380deb61ce96ea048b71cf08a7fc305baa32147ecdf4a6"
AWS = boto3.Session(region_name="eu-north-1")
ECS = AWS.client("ecs")


def readback():
    assert AWS.client("sts").get_caller_identity()["Account"] == "110156539003"
    services = ECS.describe_services(cluster=CLUSTER, services=[
        "amaris-web-staging-stateless", "amaris-staging-singleton-jobs",
    ])
    assert not services["failures"] and len(services["services"]) == 2
    revisions = {}
    for svc in services["services"]:
        name = svc["serviceName"]
        web = name == "amaris-web-staging-stateless"
        assert web or name == "amaris-staging-singleton-jobs"
        count = 2 if web else 1
        expected = {**BASELINE, "frontend": FRONTEND} if web else {"celery-worker": WORKER, "celery-beat": WORKER}
        assert svc["runningCount"] == svc["desiredCount"] == count and svc["pendingCount"] == 0
        if web:
            assert svc["placementConstraints"] == [{"type": "distinctInstance"}]
        refs = ECS.list_tasks(cluster=CLUSTER, serviceName=name)["taskArns"]
        tasks = ECS.describe_tasks(cluster=CLUSTER, tasks=refs)["tasks"]
        assert len(tasks) == count
        for task in tasks:
            assert task["healthStatus"] == "HEALTHY"
            assert task["taskDefinitionArn"] == svc["taskDefinition"]
            assert {c["name"]: c["imageDigest"] for c in task["containers"]} == expected
        revisions[name] = svc["taskDefinition"].rsplit("/", 1)[-1]
    print("PASS exact ECS revision, two replicas and worker/Beat healthy: " + json.dumps(revisions), flush=True)
    return revisions


def same_origin(req):
    return urlsplit(req.url).scheme == "https" and urlsplit(req.url).netloc == urlsplit(ORIGIN).netloc


def run():
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", FRONTEND)
    email = os.environ.get("STAGING_TEST_TUTOR_EMAIL", "")
    pwd = os.environ.get("STAGING_TEST_TUTOR_PASSWORD", "")
    assert email and pwd, "The dedicated staging tutor credentials are not configured"
    initial = readback()
    with sync_playwright() as p:
        # Never pass AWS or test-account credentials in the browser process environment.
        safe_env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "TMPDIR") if k in os.environ}
        browser = p.chromium.launch(headless=True, env=safe_env)
        with browser.new_context(viewport={"width": 390, "height": 844}, locale="en-ZA", timezone_id="Africa/Johannesburg", reduced_motion="reduce") as ctx:
            ctx.route("**/*", lambda route: route.continue_() if same_origin(route.request) else route.abort())
            page = ctx.new_page()
            page.set_default_timeout(20000)
            for route in ("", "/library", "/personnel", "/videos"):
                page.goto(ORIGIN + "/tutor/dashboard" + route, wait_until="domcontentloaded")
                page.wait_for_url(re.compile(re.escape(ORIGIN) + r"/tutor/login(?:\?.*)?$"))
            print("PASS four signed-out tutor routes return to tutor sign-in", flush=True)
            page.locator('[name="email"]').fill(email)
            page.locator('[name="password"]').fill(pwd)
            page.get_by_role("button", name="Sign in to tutor dashboard").click()
            page.wait_for_url(re.compile(re.escape(ORIGIN) + r"/tutor/dashboard(?:\?.*)?$"), timeout=45000)
            expect(page.get_by_role("heading", name="Your teaching slots", exact=True)).to_be_visible()
            for width in (320, 390, 768, 1024, 1440, 1920):
                page.set_viewport_size({"width": width, "height": 900})
                for label, heading in (("Teaching","Teaching activity"),("Performance","Student performance"),("Earnings","Payments & service activity")):
                    tab = page.get_by_role("link", name=label, exact=True)
                    tab.focus()
                    page.keyboard.press("Enter")
                    expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
                    expect(tab).to_have_attribute("aria-current", "page")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2")
                print(f"PASS genuine tutor login and keyboard navigation at {width}px", flush=True)
            for route, heading in (("/library","Library"),("/personnel","Employment and personnel forms"),("/videos","Video workspace")):
                response = page.goto(ORIGIN + "/tutor/dashboard" + route, wait_until="domcontentloaded")
                assert response and response.ok and same_origin(response.request)
                assert "no-store" in response.headers.get("cache-control","")
                expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
                if route == "/library":
                    expect(page.get_by_text("Upload a document for students")).to_be_visible()
                elif route == "/personnel":
                    expect(page.get_by_role("heading", name="Your agreements and submitted forms")).to_be_visible()
                else:
                    expect(page.get_by_role("heading", name="Lesson videos", exact=True)).to_be_visible()
                print(f"PASS real signed-in staging page: {route[1:]}", flush=True)
            page.reload(wait_until="domcontentloaded")
            expect(page.get_by_role("heading", name="Lesson videos", exact=True)).to_be_visible()
            page.get_by_role("button", name="Sign out", exact=True).click()
            page.goto(ORIGIN + "/tutor/dashboard/videos", wait_until="domcontentloaded")
            page.wait_for_url(re.compile(re.escape(ORIGIN) + r"/tutor/login(?:\?.*)?$"))
            print("PASS persistence after reload and signed-out private access denial", flush=True)
    assert readback() == initial, "AWS revisions changed during QA"


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        # Avoid emitting Playwright diagnostic bodies (which can contain private records).
        print("FAIL staging tutor acceptance:", type(exc).__name__, flush=True)
        raise SystemExit(1) from None
