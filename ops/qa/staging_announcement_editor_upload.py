"""Single disposable admin-upload check for an exact staged candidate.

Run inside the verified ECS backend container only. The caller separately
cleans the exact S3 object version returned by this program. Do not run this
against production or pass real user credentials.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit

import requests


def adopt_live_environment():
    eligible = []
    for base in Path("/proc").iterdir():
        if not base.name.isdecimal() or int(base.name) == os.getpid():
            continue
        try:
            args = (base / "cmdline").read_bytes().split(b"\0")
            if any(b"/gunicorn" in x or b"gunicorn: " in x for x in args[:4]):
                env = dict(x.split(b"=", 1) for x in (base / "environ").read_bytes().split(b"\0") if b"=" in x)
                eligible.append((int(base.name), env, base))
        except (OSError, PermissionError):
            continue
    assert eligible, "active gunicorn process not found"
    _, current, process = min(eligible, key=lambda x: x[0])
    os.environb.clear()
    os.environb.update(current)
    os.chdir(os.readlink(process / "cwd"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")


def csrf(session):
    token = session.cookies.get("csrftoken")
    assert token and re.fullmatch(r"[A-Za-z0-9]{32,64}", token)
    return token


def call(session, method, path, **kwargs):
    assert path.startswith("/admin/") or path.startswith("/api/v1/")
    # The CMS gateway and Django backend share this awsvpc task network.
    cookies = "; ".join(f"{c.name}={c.value}" for c in session.cookies)
    kwargs.setdefault("headers", {})
    kwargs["headers"].update(
        Host="16.171.164.5",
        Cookie=cookies,
        **{"X-Forwarded-Proto": "https", "Referer": "https://16.171.164.5" + path},
    )
    return session.request(method, "http://127.0.0.1:8080" + path, allow_redirects=False, timeout=9, **kwargs)


def main():
    run = sys.argv[1]
    assert re.fullmatch(r"[a-z0-9]{14,24}", run)
    origin = "https://16.171.164.5"
    adopt_live_environment()
    import boto3
    import django
    from django.conf import settings

    ref = "atyhhjwwxgzeurnwayay"
    db = settings.DATABASES["default"]
    host = str(db["HOST"] or "")
    user = str(db["USER"] or "")
    assert db["ENGINE"] == "django.db.backends.postgresql"
    assert host == f"db.{ref}.supabase.co" or (host.endswith(".pooler.supabase.com") and user.endswith("." + ref))
    assert settings.ANNOUNCEMENT_AWS_STORAGE_ENABLED
    assert settings.ACADEMY_MEDIA_BUCKET == "amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
    assert settings.ACADEMY_MEDIA_REGION == "eu-north-1"
    identity = boto3.client("sts", region_name="eu-north-1").get_caller_identity()
    assert identity["Account"] == "110156539003"
    assert ":assumed-role/amaris-staging-course-media-MediaTaskRole-H5dYl9GFCupC/" in identity["Arn"]
    django.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.sessions.models import Session
    from content.models import Announcement, AnnouncementMedia

    users = get_user_model().objects
    username = f"qa-announcement-{run}"
    title = f"QA private announcement upload {run}"
    assert not users.filter(username=username).exists()
    assert not Announcement.objects.filter(title=title).exists()
    password = secrets.token_urlsafe(32)
    fixture = ("%PDF-1.4\n% Amaris synthetic upload " + run + "\n%%EOF\n").encode()
    browser = requests.Session()
    browser.trust_env = False
    actor = users.create_superuser(username, username + "@example.test", password)
    saved = None
    try:
        login = "/admin/login/?next=/admin/"
        page = call(browser, "GET", login)
        assert page.status_code == 200
        page = call(browser, "POST", login, data={
            "csrfmiddlewaretoken": csrf(browser), "username": username, "password": password, "next": "/admin/",
        })
        assert page.status_code in (302, 303)
        assert urlsplit(page.headers["Location"]).path == "/admin/"
        editor = "/admin/content/announcement/add/"
        page = call(browser, "GET", editor)
        assert page.status_code == 200 and 'name="media-TOTAL_FORMS"' in page.text
        upload = call(browser, "POST", editor, data={
            "csrfmiddlewaretoken": csrf(browser), "title": title, "message": "Disposable fixture only",
            "priority": "0", "link_label": "", "link_url": "", "publish_at_0": "", "publish_at_1": "",
            "expires_at_0": "", "expires_at_1": "", "media-TOTAL_FORMS": "1", "media-INITIAL_FORMS": "0",
            "media-MIN_NUM_FORMS": "0", "media-MAX_NUM_FORMS": "1000",
            "media-0-kind": "pdf", "media-0-title": "Disposable proof", "media-0-order": "0", "_save": "Save",
        }, files={"media-0-file": ("qa-upload.pdf", fixture, "application/pdf")})
        assert upload.status_code in (302, 303)
        media = AnnouncementMedia.objects.get(announcement__title=title, title="Disposable proof")
        assert not media.announcement.is_published
        key = media.file.name
        assert re.fullmatch(r"marketing/announcements/aws-v1/[0-9a-f]{32}\.pdf", key)
        storage = boto3.client("s3", region_name="eu-north-1")
        meta = storage.head_object(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=key)
        assert meta.get("VersionId") and meta.get("ServerSideEncryption") == "AES256"
        saved = {"key": key, "version": meta["VersionId"]}
        print("ANNOUNCEMENT_UPLOAD_VERSION", json.dumps(saved), flush=True)
        assert meta["ContentLength"] == len(fixture)
        assert call(browser, "GET", f"/api/v1/marketing-media/{media.pk}/").status_code == 404
        signed = urlsplit(media.file.url)
        assert signed.scheme == "https" and signed.hostname == settings.ACADEMY_MEDIA_BUCKET + ".s3.eu-north-1.amazonaws.com"
        with requests.get(signed.geturl(), timeout=7, allow_redirects=False) as response:
            assert response.status_code == 200 and hmac.compare_digest(response.content, fixture)
        with requests.get(signed._replace(query="").geturl(), timeout=7, allow_redirects=False) as response:
            assert response.status_code in (401, 403)
        print("PASS_STAGING_ANNOUNCEMENT_EDITOR_UPLOAD", hashlib.sha256(fixture).hexdigest(), flush=True)
    finally:
        Announcement.objects.filter(title=title).delete()
        if key := browser.cookies.get(settings.SESSION_COOKIE_NAME):
            Session.objects.filter(session_key=key).delete()
        actor.delete()
        assert not Announcement.objects.filter(title=title).exists()
        assert not users.filter(username=username).exists()
        print("PASS_STAGING_ANNOUNCEMENT_EDITOR_DB_CLEANUP", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Exceptions from the HTTP client can include a short-lived signed URL.
        from traceback import extract_tb
        print(type(error).__name__, [(x.name, x.lineno) for x in extract_tb(error.__traceback__)], flush=True)
        sys.exit(1)
