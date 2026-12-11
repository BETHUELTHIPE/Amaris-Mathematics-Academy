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

    from base64 import b64decode
    from datetime import timedelta
    from io import BytesIO
    from PIL import Image
    from reportlab.pdfgen import canvas
    from django.utils import timezone
    marker = "Written text for staging QA " + run
    scope = Announcement.objects.filter(title=title, message=marker)
    if sys.argv[2] == "cleanup":
        scope.delete()
        users.filter(username=username,email=username+"@example.test").delete()
        assert not scope.exists()
        print("FIXTURE_DATABASE_CLEAN",flush=True)
        return
    assert sys.argv[2]=="publish" and not scope.exists() and not users.filter(username=username).exists()
    out=BytesIO()
    Image.new("RGB",(42,42),"navy").save(out,format="PNG")
    png=out.getvalue()
    out=BytesIO()
    c=canvas.Canvas(out)
    c.drawString(70,220,marker)
    c.save()
    fixtures=[("video","QA sample video","sample.webm","video/webm",b64decode("GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAARtEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHWTbuMU6uEElTDZ1OsggEjTbuMU6uEHFO7a1OsggRX7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsCrXsYMPQkBNgIxMYXZmNjEuNy4xMDNXQYxMYXZmNjEuNy4xMDNEiYhAj0AAAAAAABZUrmvIrgEAAAAAAAA/14EBc8WIkNoJQ5RHc5KcgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4QCYloA4JCwgYC6gWCagQJVsIRVuYEBElTDZ/tzc59jwIBnyJlFo4dFTkNPREVSRIeMTGF2ZjYxLjcuMTAzc3PWY8CLY8WIkNoJQ5RHc5JnyKFFo4dFTkNPREVSRIeUTGF2YzYxLjE5LjEwMSBsaWJ2cHhnyKFFo4hEVVJBVElPTkSHkzAwOjAwOjAxLjAwMDAwMDAwMAAfQ7Z1Qq7ngQCj0YEAAIBQBQCdASqAAGAAAEcIhYWIhYSIAgICdaoD+AIGoJkac5BDXVnOQQ11ZzkENdWc5BDXVgAA/v9NEv/8WFfxYV/FhX/xYV/8/M7txfzmAKOXgQAoAPEBAAUQrAAYABhYL/QACIGoYACjl4EAUADxAQAFEKwAGAAYWC/0AAiBqGAAo5eBAHgA8QEABRCsABgAGFgv9AAIgahgAKOXgQCgAPEBAAUQrAAYABhYL/QACIGoYACjl4EAyADxAQAFEKwAGAAYWC/0AAiBqGAAo5eBAPAA8QEABRCsABgAGFgv9AAIgahgAKOXgQEYAPEBAAUQEBRgAGFgv9AAIgahgACjl4EBQADxAQAFEKwAGAAYWC/0AAiBqGAAo5eBAWgA8QEABRCsABgAGFgv9AAIgahgAKOXgQGQAPEBAAUQrAAYABhYL/QACIGoYACjl4EBuADxAQAFEKwAGAAYWC/0AAiBqGAAo5eBAeAA8QEABRCsABgAGFgv9AAIgahgAKOXgQIIAPEBAAUQrAAYABhYL/QACIGoYACjl4ECMADxAQAFEKwAGAAYWC/0AAiBqGAAo5eBAlgA8QEABRCsABgAGFgv9AAIgahgAKOXgQKAAPEBAAUQrAAYABhYL/QACIGoYACjl4ECqADxAQAFEKwAGAAYWC/0AAiBqGAAo5eBAtAA8QEABRAQFGAAYWC/0AAiBqGAAKOXgQL4APEBAAUQrAAYABhYL/QACIGoYACjl4EDIADxAQAFEKwAGAAYWC/0AAiBqGAAo5eBA0gA8QEABRCsABgAGFgv9AAIgahgAKOXgQNwAPEBAAUQrAAYABhYL/QACIGoYACjl4EDmADxAQAFEKwAGAAYWC/0AAiBqGAAo5eBA8AA8QEABRCsABgAGFgv9AAIgahgABxTu2uRu4+zgQC3iveBAfGCAaPwgQM=")),
              ("image","QA sample image","sample.png","image/png",png),
              ("pdf","QA sample PDF","sample.pdf","application/pdf",out.getvalue())]
    password=secrets.token_urlsafe(32)
    actor=users.create_superuser(username,username+"@example.test",password)
    browser=requests.Session()
    browser.trust_env=False
    try:
        login="/admin/login/?next=/admin/"
        assert call(browser,"GET",login).status_code==200
        signed_in=call(browser,"POST",login,data={"csrfmiddlewaretoken":csrf(browser),"username":username,"password":password,"next":"/admin/"})
        assert signed_in.status_code in (302,303) and urlsplit(signed_in.headers["Location"]).path=="/admin/"
        editor="/admin/content/announcement/add/"
        page=call(browser,"GET",editor)
        assert page.status_code==200 and 'name="media-TOTAL_FORMS"' in page.text
        expires=timezone.localtime()+timedelta(minutes=8)
        form={"title":title,"message":marker,"priority":"0","is_published":"on",
              "link_label":"","link_url":"","publish_at_0":"","publish_at_1":"",
              "expires_at_0":expires.strftime("%Y-%m-%d"),"expires_at_1":expires.strftime("%H:%M:%S"),
              "media-TOTAL_FORMS":"3","media-INITIAL_FORMS":"0","media-MIN_NUM_FORMS":"0","media-MAX_NUM_FORMS":"1000",
              "_save":"Save", "csrfmiddlewaretoken":csrf(browser)}
        uploads={}
        for i,(kind,label,name,mime,data) in enumerate(fixtures):
            form.update({f"media-{i}-kind":kind,f"media-{i}-title":label,f"media-{i}-order":str(i)})
            uploads[f"media-{i}-file"]=(name,data,mime)
        result=call(browser,"POST",editor,data=form,files=uploads)
        assert result.status_code in (302,303)
        notice=scope.get(is_published=True)
        assert notice.expires_at and notice.expires_at>timezone.now()
        assert notice.media.count()==3
        storage=boto3.client("s3",region_name="eu-north-1")
        for kind,label,name,mime,data in fixtures:
            media=notice.media.get(kind=kind,title=label)
            key=media.file.name
            assert re.fullmatch(r"marketing/announcements/aws-v1/[0-9a-f]{32}\.(webm|png|pdf)",key)
            state=storage.head_object(Bucket=settings.ACADEMY_MEDIA_BUCKET,Key=key)
            assert state.get("VersionId") and state.get("ServerSideEncryption")=="AES256" and state["ContentLength"]==len(data)
            print("STAGING_FIXTURE_OBJECT",json.dumps({"kind":kind,"key":key,"version":state["VersionId"],
                  "sha256":hashlib.sha256(data).hexdigest(),"pk":media.pk}),flush=True)
        print("FIXTURE_PUBLISHED_VIA_DJANGO_ADMIN",flush=True)
    finally:
        if key:=browser.cookies.get(settings.SESSION_COOKIE_NAME):
            Session.objects.filter(session_key=key).delete()
        actor.delete()


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        from traceback import extract_tb
        print(type(error).__name__,[(x.name,x.lineno) for x in extract_tb(error.__traceback__)],flush=True)
        sys.exit(1)
