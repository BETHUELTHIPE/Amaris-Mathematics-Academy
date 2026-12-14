"""Exercise the live staging Library through a temporary, synthetic paid student."""

import hashlib
import json
import os
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from uuid import UUID

import boto3
from botocore.exceptions import ClientError
from playwright.sync_api import expect, sync_playwright
from pypdf import PdfReader

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
PROJECT = "atyhhjwwxgzeurnwayay"
MANAGEMENT = f"https://api.supabase.com/v1/projects/{PROJECT}"
AUTH = f"https://{PROJECT}.supabase.co/auth/v1"
ORIGINS = ("https://51.20.206.175", "https://16.171.164.5")
ROOT = Path(__file__).resolve().parents[2]
PDF_ID = "caps-caps-mathematics-10-en-learner-pdf"
PDF = next(row for row in json.loads(
    (ROOT / "backend/content/student_textbook_catalog.json").read_text()
)["books"] if row["id"] == PDF_ID)
LIBRARY = "/dashboard/library"
CATALOGUE = LIBRARY + "/textbooks"
EXAM_ARCHIVE = "https://www.education.gov.za/Examinations/NSCPastExaminationpapers/tabid/593/Default.aspx"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def query(url, method, headers, acceptable, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(url, method=method, headers={**headers, "Content-Type": "application/json"}, data=data)
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            if response.status not in acceptable:
                raise RuntimeError("Staging Auth API returned an unexpected status")
            content = response.read(500_000)
            return json.loads(content) if content else None
    except HTTPError as error:
        raise RuntimeError(f"Staging Auth API returned HTTP {error.code}") from None


def staging_origin():
    for origin in ORIGINS:
        try:
            with build_opener(NoRedirect()).open(origin + "/login", timeout=8) as response:
                if response.status == 200 and response.geturl() == origin + "/login":
                    return origin
        except (URLError, TimeoutError):
            continue
    raise RuntimeError("No authorized staging origin has valid HTTPS")


def modify_fixture(user_id, tag, action):
    if not re.fullmatch(r"[a-z0-9]{20}", tag) or str(UUID(user_id)) != user_id or action not in {"seed", "cleanup"}:
        raise RuntimeError("Invalid staging fixture marker")
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    ecs = boto3.client("ecs", region_name=REGION)
    ssm = boto3.client("ssm", region_name=REGION)
    service, = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"]
    history = ecs.list_service_deployments(cluster=CLUSTER, service=SERVICE, maxResults=1)["serviceDeployments"]
    if len(history) != 1 or history[0]["status"] != "SUCCESSFUL":
        raise RuntimeError("ECS has not completed the native staging release")
    arns = ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING")["taskArns"]
    replicas = ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"]
    tasks = [row for row in replicas if row["taskDefinitionArn"] == service["taskDefinition"] and row["healthStatus"] == "HEALTHY"]
    if len(replicas) != 2 or len(tasks) != 2:
        raise RuntimeError("The paid fixture requires two healthy sole-revision staging replicas")
    expected = {
        "backend": os.environ["EXPECTED_LIBRARY_BACKEND_DIGEST"],
        "frontend": os.environ["EXPECTED_LIBRARY_FRONTEND_DIGEST"],
    }
    for task in tasks:
        image_digests = {row["name"]: row["imageDigest"] for row in task["containers"]}
        if any(not re.fullmatch(r"sha256:[a-f0-9]{64}", digest) or image_digests.get(name) != digest
               for name, digest in expected.items()):
            raise RuntimeError("The verified Library candidate is not on both staging replicas")
    target = tasks[0]
    backend, = [row for row in target["containers"] if row["name"] == "backend"]
    runtime = backend["runtimeId"]
    if not re.fullmatch(r"[0-9a-f]{64}", runtime):
        raise RuntimeError("Unexpected staging backend identifier")
    host, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[target["containerInstanceArn"]]
    )["containerInstances"]
    instance = host["ec2InstanceId"]
    fixture_source = (
        f"USER_ID, TAG, ACTION = {(user_id, tag, action)!r}\n"
        + Path(__file__).with_name("staging_runtime_env.py").read_text()
        + "\n"
        + Path(__file__).with_name("student_fixture.py").read_text()
    )
    command = f"timeout --kill-after=2 35 docker exec -i {runtime} python - <<'QA_FIXTURE'\n{fixture_source}\nQA_FIXTURE"
    command_id = ssm.send_command(
        InstanceIds=[instance], DocumentName="AWS-RunShellScript", TimeoutSeconds=45,
        Parameters={"commands": [command], "executionTimeout": ["40"]},
        Comment=f"Staging synthetic Library order fixture {action}",
    )["Command"]["CommandId"]
    for _ in range(19):
        time.sleep(3)
        try:
            invocation = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance)
        except ClientError as error:
            if error.response["Error"]["Code"] != "InvocationDoesNotExist":
                raise
            continue
        state = invocation["Status"]
        if state in {"Pending", "InProgress", "Delayed"}:
            continue
        marker = f"LIBRARY_QA_FIXTURE_{action.upper()}_VERIFIED"
        if state != "Success" or marker not in invocation.get("StandardOutputContent", "").splitlines():
            raise RuntimeError(f"Staging paid fixture {action} failed ({state})")
        return
    raise TimeoutError("Staging paid fixture operation timed out")


def s3_textbook_host(url):
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https" and not parsed.username and not parsed.password and not parsed.port
        and bool(re.fullmatch(r"[a-z0-9-]+\.s3(?:\.eu-north-1)?\.amazonaws\.com", parsed.hostname or ""))
    )


def check_live_download(response, disposition, *, check_topic=False):
    if response.status != 302 or "no-store" not in response.headers.get("cache-control", ""):
        raise RuntimeError(f"The paid browser download endpoint returned HTTP {response.status}")
    url = response.headers["location"]
    if not s3_textbook_host(url):
        raise RuntimeError("Unexpected bookstore redirect host")
    digest = hashlib.sha256()
    saved = BytesIO()
    total = 0
    try:
        with urlopen(url, timeout=18) as pdf:
            if not s3_textbook_host(pdf.url):
                raise RuntimeError("The textbook response left the expected AWS S3 hostname")
            if not pdf.headers.get("Content-Disposition", "").lower().startswith(disposition):
                raise RuntimeError("The textbook response did not match the requested view or download mode")
            if pdf.status != 200 or pdf.headers.get_content_type() != "application/pdf":
                raise RuntimeError("The browser redirect did not lead to an accessible PDF")
            while chunk := pdf.read(128 * 1024):
                total += len(chunk)
                if total > PDF["bytes"]:
                    raise RuntimeError("The downloaded book exceeds the verified size")
                digest.update(chunk)
                if check_topic:
                    saved.write(chunk)
    except HTTPError as error:
        raise RuntimeError(f"The private textbook download returned HTTP {error.code}") from None
    if digest.hexdigest() != PDF["sha256"] or total != PDF["bytes"]:
        raise RuntimeError("The downloaded textbook does not match the S3 catalogue")
    if check_topic:
        saved.seek(0)
        pages = PdfReader(saved).pages
        present = any(re.search(r"\bnumber\s+patterns\b", page.extract_text(), re.I) for page in pages[:30])
        print(f"LIVE_STAGING_GRADE_10_TEXTBOOK_NUMBER_PATTERNS_TOPIC={present}", flush=True)


def acceptance(origin, email, password, tag):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ["CHROME"])
        with browser.new_context(viewport={"width": 1366, "height": 900}) as context:
            if context.request.get(origin + CATALOGUE, max_redirects=0).status != 401:
                raise RuntimeError("Staging Library allowed anonymous catalogue access")
            page = context.new_page()
            page.goto(origin + "/login?next=%2Fdashboard%2Forders", wait_until="domcontentloaded")
            page.locator('input[name="email"]').first.fill(email)
            page.locator('input[name="password"]').fill(password)
            page.get_by_role("button", name="Log in securely").click()
            page.wait_for_url(origin + "/dashboard/orders", timeout=28_000)
            expect(page.get_by_text(f"Library release QA {tag}", exact=True)).to_be_visible(timeout=16_000)
            expect(page.get_by_text("Paid", exact=True).first).to_be_visible()
            page.goto(origin + LIBRARY, wait_until="domcontentloaded")
            expect(page.get_by_role("heading", name="My Library")).to_be_visible(timeout=20_000)
            region = page.get_by_role("region", name="My textbooks")
            region.get_by_label("Language").select_option("en")
            heading = page.get_by_role("heading", name=PDF["title"], exact=True)
            card = region.get_by_role("article").filter(has=heading)
            for text, mode, disposition in (("Read online", "read", "inline"), ("Download PDF", "download", "attachment")):
                link = card.get_by_role("link", name=text)
                expect(link).to_be_visible(timeout=20_000)
                path = link.get_attribute("href")
                if path != f"{CATALOGUE}/{PDF_ID}?mode={mode}":
                    raise RuntimeError("The student textbook link did not match the verified catalogue")
                check_live_download(context.request.get(origin + path, max_redirects=0), disposition,
                                    check_topic=mode == "download")
            print("LIVE_STAGING_PAID_STUDENT_LIBRARY_PDF_VERIFIED", flush=True)
            page.goto(origin + "/dashboard/exam-papers", wait_until="domcontentloaded")
            expect(page.get_by_role("heading", name="Official exam archives")).to_be_visible(timeout=16_000)
            archive = page.get_by_role("link", name=re.compile(r"^Browse exam papers and memos"))
            if archive.get_attribute("href") != EXAM_ARCHIVE:
                raise RuntimeError("The student archive link did not match the verified DBE destination")
            with page.expect_popup(timeout=30_000) as new_tab:
                archive.click()
            popup = new_tab.value
            popup.wait_for_url(re.compile(r"^https://www\.education\.gov\.za/"), timeout=30_000)
            if urlsplit(popup.url).hostname != "www.education.gov.za":
                raise RuntimeError("The signed-in archive link did not open the DBE website")
            print("LIVE_STAGING_PAID_STUDENT_OFFICIAL_DBE_ARCHIVE_VERIFIED", flush=True)
            mathematics = page.get_by_role("listitem").filter(has_text="Mathematics Paper 1 · English")
            links = [mathematics.get_by_role("link", name=re.compile(r"^Open " + label)).get_attribute("href")
                     for label in ("question paper", "memorandum")]
            with ThreadPoolExecutor(max_workers=2) as pool:
                for valid in pool.map(verify_official_pdf, links):
                    if not valid:
                        raise RuntimeError("An official sample paper or memorandum did not return a PDF")
            print("LIVE_STAGING_PAID_STUDENT_OFFICIAL_PAPER_AND_MEMO_VERIFIED", flush=True)
            separate = context.request.get(origin + "/dashboard/exam-preparations", max_redirects=0)
            print(f"LIVE_STAGING_SEPARATE_TOPIC_ARCHIVE_HTTP={separate.status}", flush=True)


def verify_official_pdf(target):
    if not target:
        return False
    parsed = urlsplit(target)
    if parsed.scheme != "https" or parsed.hostname != "www.education.gov.za" or parsed.username or parsed.password:
        return False
    try:
        with urlopen(Request(target, headers={"User-Agent": "Mozilla/5.0"}), timeout=22) as response:
            return urlsplit(response.url).hostname == "www.education.gov.za" and response.read(5) == b"%PDF-"
    except (URLError, TimeoutError):
        return False


def main():
    origin = staging_origin()
    operator = {"Authorization": "Bearer " + os.environ["SUPABASE_ACCESS_TOKEN"]}
    keys = query(MANAGEMENT + "/api-keys?reveal=true", "GET", operator, {200})
    key, = [row["api_key"] for row in keys if row.get("name") == "service_role" and row.get("api_key", "").startswith("eyJ")]
    admin = {"apikey": key, "Authorization": "Bearer " + key}
    tag = secrets.token_hex(10)
    email = f"library-release-{tag}@amaris-staging.invalid"
    password = secrets.token_urlsafe(32) + "!9aA"
    user = query(AUTH + "/admin/users", "POST", admin, {200, 201}, {
        "email": email, "password": password, "email_confirm": True,
        "user_metadata": {"full_name": "Staging Library QA", "first_name": "Library", "last_name": "QA"},
    })
    user_id = str(UUID(user["id"]))
    if user["email"] != email:
        raise RuntimeError("Staging Auth did not return the expected test user")
    try:
        modify_fixture(user_id, tag, "seed")
        acceptance(origin, email, password, tag)
    finally:
        try:
            modify_fixture(user_id, tag, "cleanup")
        finally:
            query(AUTH + "/admin/users/" + user_id, "DELETE", admin, {200, 204})
        print("LIVE_STAGING_LIBRARY_SYNTHETIC_FIXTURE_REMOVED", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"Live staging Library browser check stopped ({type(error).__name__})") from None
