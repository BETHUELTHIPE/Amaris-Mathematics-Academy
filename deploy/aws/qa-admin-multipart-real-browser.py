"""Actual Chromium Admin upload against disposable Django + private staging S3."""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import traceback
import zlib
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import boto3
from botocore.exceptions import ClientError
from playwright.sync_api import expect, sync_playwright

ACCOUNT = "110156539003"
REGION = "eu-north-1"
BUCKET = f"amaris-mathematics-academy-media-stage-{ACCOUNT}-{REGION}"
S3_HOST = f"{BUCKET}.s3.{REGION}.amazonaws.com"
ORIGIN = "https://16.171.164.5"
BACKEND = "http://127.0.0.1:8100"
TEMP = Path(os.environ["RUNNER_TEMP"])
CLIP = TEMP / "qa-admin-multipart.mp4"
JOURNAL = TEMP / "qa-admin-multipart.json"
PREFIX_PATTERN = re.compile(r"academy-media/videos/[a-f0-9]{32}\.mp4")
s3 = boto3.client("s3", region_name=REGION)


def assert_identity():
    assert boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT
    assert s3.get_bucket_versioning(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT)["Status"] == "Enabled"


def args_for(key):
    assert PREFIX_PATTERN.fullmatch(key)
    return {"Bucket": BUCKET, "Key": key, "ExpectedBucketOwner": ACCOUNT}


def absent(key):
    try:
        s3.head_object(**args_for(key))
    except ClientError as exc:
        assert exc.response["Error"]["Code"] in {"404", "NotFound", "NoSuchKey"}
    else:
        raise AssertionError("Private QA key is not empty")


def claims(ticket):
    # This exact JSON comes only from the local isolated server's successful response.
    # Extract its scope/session for the cleanup journal; the app validates its signature.
    payload = ticket.split(":", 1)[0]
    compressed = payload.startswith(".")
    payload = payload.lstrip(".")
    data = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    return json.loads(zlib.decompress(data) if compressed else data)


def test():
    assert_identity()
    assert not JOURNAL.exists()
    size = CLIP.stat().st_size
    assert size == 101 * 1024 * 1024
    with CLIP.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    staff = json.loads(Path(os.environ["QA_VIDEO_ADMIN_ID_FILE"]).read_text())
    identity = staff["id"]
    signed = {}
    approved = {}
    puts = {}

    def forward(route):
        parsed = urlsplit(route.request.url)
        assert parsed.netloc == urlsplit(ORIGIN).netloc and parsed.scheme == "https"
        headers = {
            **route.request.all_headers(),
            "host": parsed.netloc,
            "x-forwarded-host": parsed.netloc,
            "x-forwarded-proto": "https",
        }
        target = BACKEND + parsed.path + ("?" + parsed.query if parsed.query else "")
        options = {"url": target, "headers": headers, "max_redirects": 0, "timeout": 30000}
        if route.request.method == "POST" and route.request.post_data_buffer is not None:
            # Preserve the browser\'s multipart-encoded Admin form body exactly; let the proxy recalculate length.
            headers.pop("content-length", None)
            options["post_data"] = route.request.post_data_buffer
        reply = route.fetch(**options)
        if parsed.path == "/admin/content/videoasset/add/" and route.request.method == "POST":
            print(f"Admin actual Save form POST: HTTP {reply.status}.", flush=True)
        if parsed.path.endswith("/begin-upload/") and route.request.method == "POST":
            control = route.request.post_data_json
            action = control["action"]
            print(f"Admin {action}: HTTP {reply.status}.", flush=True)
            assert reply.status == 200 and control["provider"] == "s3" and not control["asset"]
            response = reply.json()
            if action == "multipart_start":
                assert not approved
                assert response["part_count"] == 4 and response["part_size"] == 32 * 1024 ** 2
                data = claims(response["ticket"])
                assert data["actor"] == identity and data["asset"] == "" and data["scope"] == "admin"
                assert data["bucket"] == BUCKET and data["region"] == REGION and data["size"] == size
                assert PREFIX_PATTERN.fullmatch(data["key"]) and data["upload"] and len(data["upload"]) < 1025
                absent(data["key"])
                approved.update(
                    key=data["key"], upload=data["upload"], sha256=digest, session=data["session"], size=size
                )
                temp = JOURNAL.with_suffix(".partial")
                temp.write_text(json.dumps(approved))
                temp.chmod(0o600)
                temp.replace(JOURNAL)
            elif action == "multipart_sign":
                (part,) = response["parts"]
                url = urlsplit(part["url"])
                query = parse_qs(url.query)
                number = part["part_number"]
                assert url.scheme == "https" and url.netloc == S3_HOST
                assert unquote(url.path.lstrip("/")) == approved["key"]
                assert query["uploadId"] == [approved["upload"]] and query["partNumber"] == [str(number)]
                assert "content-length" in query["X-Amz-SignedHeaders"][0].split(";")
                signed[number] = part["url"]
            elif action == "multipart_complete":
                assert response["ticket"] and set(puts) == {1, 2, 3, 4}
            else:
                raise AssertionError("Unexpected control action")
        route.fulfill(response=reply)

    def protect(route):
        parsed = urlsplit(route.request.url)
        if (parsed.scheme == "https" and parsed.netloc == S3_HOST
                and route.request.method == "OPTIONS" and route.request.url in signed.values()):
            route.continue_()
            return
        if parsed.scheme == "https" and parsed.netloc == S3_HOST and route.request.method == "PUT":
            query = parse_qs(parsed.query)
            number = int(query["partNumber"][0])
            if signed.get(number) == route.request.url and number not in puts:
                puts[number] = 1
                route.continue_()
                return
            # A transient S3 retry may use the same signed URL in the same second.
            if signed.get(number) == route.request.url and puts.get(number, 0) < 3:
                puts[number] += 1
                route.continue_()
                return
        route.abort()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True, env={k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}
        )
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_default_timeout(30_000)
        page.route("**/*", protect)
        page.route(ORIGIN + "/**", forward)
        add = ORIGIN + "/admin/content/videoasset/add/"
        page.goto(add, wait_until="domcontentloaded")
        assert urlsplit(page.url).path == "/admin/login/"
        page.context.add_cookies([{
            "name": staff["name"], "value": staff["session"], "url": ORIGIN,
            "httpOnly": True, "secure": True, "sameSite": "Lax",
        }])
        assert page.goto(add, wait_until="domcontentloaded").status == 200
        assert page.url == add
        print("PASS: anonymous browser was redirected; isolated Django-authenticated staff can open Add video.", flush=True)
        controls = page.locator("[data-academy-upload]")
        expect(controls).to_have_attribute("data-s3", "yes")
        expect(controls).to_have_attribute("data-vimeo", "no")
        page.locator("#id_title").fill("Private multipart QA admin clip")
        page.locator("#id_provider").select_option("s3")
        page.locator("#academy-video-file").set_input_files(CLIP)
        controls.get_by_role("button", name="Upload video").click()
        expect(controls.locator("[data-upload-status]")).to_contain_text(
            "File received. Save this video record.", timeout=180_000
        )
        with page.expect_response(
            lambda response: response.request.method == "POST" and response.url == add, timeout=30_000,
        ) as saving:
            page.locator('input[name="_save"]').click()
        saved = saving.value
        if saved.status == 200:
            page.wait_for_load_state("domcontentloaded")
            errors = page.locator(".form-group").filter(has=page.locator(".errorlist")).count()
            print(f"Admin Add page returned with {errors} visible field error groups.", flush=True)
        assert saved.status in (302, 303)
        print("PASS: role-limited staff saved a private Django video asset after the four actual S3 parts.", flush=True)
        browser.close()
    assert approved and set(puts) == {1, 2, 3, 4}
    code = (
        "from content.models import VideoAsset;"
        "from django.db import connection;"
        "assert connection.settings_dict['NAME']=='admin_video_e2e';"
        "assert VideoAsset.objects.filter(title='Private multipart QA admin clip',provider='s3',"
        f"aws_media_key={approved['key']!r},is_published=False).count()==1"
    )
    result = subprocess.run(
        ["docker", "exec", "admin-video-api", "python", "manage.py", "shell", "-c", code],
        timeout=30, capture_output=True, check=False,
    )
    assert result.returncode == 0
    print("PASS: the isolated PostgreSQL row carries the exact S3 key and is still unpublished.", flush=True)


def cleanup():
    if not JOURNAL.exists():
        print("No admin QA multipart object was journaled.")
        return
    assert_identity()
    record = json.loads(JOURNAL.read_text())
    args = args_for(record["key"])
    try:
        head = s3.head_object(**args)
    except ClientError as exc:
        assert exc.response["Error"]["Code"] in {"404", "NotFound", "NoSuchKey"}
        try:
            s3.abort_multipart_upload(**args, UploadId=record["upload"])
        except ClientError as finished:
            assert finished.response["Error"]["Code"] == "NoSuchUpload"
        print("PASS: only the exact unfinished admin QA session was aborted.", flush=True)
    else:
        assert head["Metadata"].get("video-session") == record["session"]
        assert head["ContentLength"] == record["size"] and head["ServerSideEncryption"] == "AES256"
        version = head["VersionId"]
        assert version and version != "null"
        obj = s3.get_object(**args, VersionId=version, IfMatch=head["ETag"])
        with obj["Body"] as body:
            assert hashlib.file_digest(body, "sha256").hexdigest() == record["sha256"]
        s3.delete_object(**args, VersionId=version)
        try:
            s3.head_object(**args, VersionId=version)
        except ClientError as gone:
            assert gone.response["Error"]["Code"] in {"404", "NotFound", "NoSuchVersion"}
        else:
            raise AssertionError("Private QA version still exists")
        print("PASS: full 101 MiB SHA-256 confirmed; deleted only the exact private admin QA object version.")
    JOURNAL.unlink()


if __name__ == "__main__":
    try:
        {"test": test, "cleanup": cleanup}[sys.argv[1]]()
    except Exception as exc:
        frames = [f"{f.name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)
                  if f.filename.endswith("qa-admin-multipart-real-browser.py")]
        print(f"BLOCK: {type(exc).__name__} at {', '.join(frames)}; no signed URLs or actor credentials shown.")
        raise SystemExit(1) from None
