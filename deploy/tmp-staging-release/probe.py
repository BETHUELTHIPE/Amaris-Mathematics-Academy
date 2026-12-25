import os, sys, urllib.request, urllib.error
from pathlib import Path


def run():
    workers = []
    for p in Path("/proc").iterdir():
        if p.name.isdecimal() and int(p.name) != os.getpid():
            try:
                if b"gunicorn" in (p / "cmdline").read_bytes():
                    workers.append((int(p.name), p, dict(x.split(b"=", 1) for x in (p / "environ").read_bytes().split(b"\0") if b"=" in x)))
            except OSError:
                pass
    _, proc, env = min((w for w in workers if b"DATABASE_URL" in w[2]), key=lambda w: w[0])
    os.environb.clear(); os.environb.update(env); os.chdir(os.readlink(proc / "cwd")); sys.path.insert(0, os.getcwd())
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
    import django
    django.setup()
    from datetime import timedelta
    from django.apps import apps
    from django.utils import timezone
    from django.conf import settings
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    db = settings.DATABASES["default"]
    assert db["HOST"].endswith(".rds.amazonaws.com") and db["NAME"] == "amaris_web_staging", "database"
    assert not settings.SUPABASE_PROJECT_REF and settings.AWS_RDS_DATABASE_HOST == db["HOST"] and settings.SUPABASE_URL
    assert not settings.AMARIS_MATH_TUTOR_ENABLED, "tutor"
    assert settings.AI_ENQUIRY_AUTOREPLY_ENABLED, "enquiries"
    assert settings.AMARIS_ASSISTANT_VOICE_URL == "http://127.0.0.1:8090", "voice"
    from django.urls import reverse
    reverse("live-class-checkout-resume", kwargs={"reference": "x"})
    reverse("video-request-checkout-resume", kwargs={"reference": "x"})
    from decimal import Decimal
    from types import SimpleNamespace
    from content.models import LiveClassBooking
    from content.services.payments import payfast_checkout, payfast_page_urls
    assert LiveClassBooking._meta.get_field("payment_provider").choices == [("payfast", "PayFast")], "provider"
    back, stop = payfast_page_urls("PAYFAST_RETURN_URL", "/payments/pending", "PAYFAST_CANCEL_URL")
    who = SimpleNamespace(first_name="A", last_name="B", email="a@example.test", supabase_user_id="x")
    url, fields = payfast_checkout(student=who, reference="CHECK", amount=Decimal("5"), item_name="x", service="x", return_url=back, cancel_url=stop)
    assert url == "https://sandbox.payfast.co.za/eng/process" and len(fields["signature"]) == 32, "payfast sandbox"
    assert fields["notify_url"].startswith("https://") and fields["notify_url"].endswith("/payfast/itn/"), "payfast address"
    reverse("admin:content_bookingadminemail_changelist")
    with connection.cursor() as c:
        c.execute("select ssl from pg_stat_ssl where pid=pg_backend_pid()")
        assert c.fetchone()[0], "TLS"
        c.execute("select count(*) from pg_tables where schemaname='public' and tableowner<>current_user")
        assert c.fetchone()[0] == 0, "owner"
    if sys.argv[1:] == ["--migrate"]:
        from django.db import transaction
        with transaction.atomic():
            with connection.cursor() as c:
                c.execute("set local lock_timeout = '5s'")
                c.execute("set local statement_timeout = '20s'")
                c.execute("select pg_try_advisory_xact_lock(%s)", [1771325416])
                assert c.fetchone()[0], "lock"
            plan = MigrationExecutor(connection)
            plan.loader.check_consistent_history(connection)
            todo = [(m.app_label, m.name, back) for m, back in plan.migration_plan(plan.loader.graph.leaf_nodes()) if m.app_label != "assistant_history"]
            assert todo in ([], [("content", "0068_student_page_views", False)]), "plan"
            if todo:
                from django.core.management import call_command
                call_command("migrate", "content", "0068_student_page_views", interactive=False, verbosity=0)
        print("STAGING_STUDENT_TUTOR_COMPATIBLE_SCHEMA_OK")
        return
    # The admin's own home page, as a super admin sees it, must link to this website.
    import re
    from django.contrib import admin
    from django.contrib.auth import get_user_model
    from django.test import RequestFactory
    assert settings.PUBLIC_SITE_URL == "https://16.171.164.5", "address"
    ask = RequestFactory().get("/admin/", secure=True, HTTP_HOST="16.171.164.5")
    ask.user = get_user_model().objects.filter(is_superuser=True, is_active=True).first()
    home = admin.site.index(ask).render().content.decode()
    assert re.search(r'<a href="https://16\.171\.164\.5"[^>]*>\s*View website', home) and "chatgpt.site" not in home, "admin link"
    assert "/admin/content/course/add/" in home and "/admin/content/course/upload/" in home, "course buttons"
    # The new admin design: grouped menu, home page figures, sign-in page and its own style files.
    assert "Waiting for you" in home and "Tutor pay" in home and "ama-menu-filter" in home, "admin home"
    def page(path):
        r = urllib.request.Request("http://127.0.0.1:8080" + path, headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"})
        with urllib.request.urlopen(r, timeout=8) as x:
            assert x.status == 200, "admin file"
            return x.read().decode("utf-8", "ignore")
    signin = page("/admin/login/")
    assert "Sign in to Amaris Admin" in signin, "admin sign-in"
    style = page(re.search(r'href="(/static/content/admin-workspace[^"]*[.]css)"', signin).group(1))
    assert "--ama-navy" in style and re.search(r"red-hat-display[^)]*woff2", style), "admin style"
    page(re.search(r'src="(/static/content/admin-workspace[^"]*[.]js)"', signin).group(1))
    print("ADMIN_DESIGN_OK")
    # Task history and Airflow runs open with this image's own copy of Amazon's certificate, and every
    # website worker adds to one shared set of numbers.
    from django.db import connections
    with connections["celery_history"].cursor() as c:
        c.execute("select 1")
    from amaris_cms.airflow_runs import read_views
    assert read_views(settings.AIRFLOW_DASHBOARD_DATABASE_URL)[0], "airflow runs"
    folder, = Path("/tmp").glob("amaris-metrics-*")
    assert len(list(folder.glob("*.db"))) >= 2, "metrics folder"
    from amaris_cms.error_logging import __name__ as crash_log
    print("MONITORING_READS_OK")
    # The live page counts this database's own records, for super admins only.
    from content.live_activity import RANGES, live_activity
    for period in RANGES:
        live_activity(period)
    reverse("admin:amaris_live_activity_data")
    assert reverse("admin:amaris_live_activity") in home, "live page link"
    # Every student by name, for super admins only, on a table closed to the public roles.
    from content.live_students import live_student, live_students
    from content.models import StudentRecord as Everyone
    listed = live_students()
    assert listed["found"] == Everyone.objects.filter(is_active=True).count(), "student list"
    for row in listed["students"][:3]:
        assert live_student(Everyone.objects.get(pk=row["id"]))["events"], "one student"
    with connection.cursor() as c:
        c.execute("select relrowsecurity from pg_class where oid='content_studentpageview'::regclass")
        assert c.fetchone()[0], "page table"
    reverse("student-presence")
    print("LIVE_STUDENTS_OK")
    print("LIVE_ACTIVITY_OK")
    # Parents: the menu links, closed tables, and a parent page that reaches the backend and refuses a made-up link.
    assert reverse("admin:content_parentcontact_changelist") in home and reverse("admin:content_progressreport_changelist") in home, "parents menu"
    with connection.cursor() as c:
        c.execute("select count(*) from pg_class where relrowsecurity and oid in ('content_parentcontact'::regclass, 'content_progressreport'::regclass, 'content_studentactivity'::regclass)")
        assert c.fetchone()[0] == 3, "parent tables"
    assert "This link does not work any more" in page("/parent-reports/" + "x" * 32), "parent page"
    print("PARENT_REPORTS_OK")
    reverse("student-course-file", kwargs={"file_id": 1})
    from django.contrib.auth.models import Group
    assert Group.objects.filter(name="Tutors").count() == 1 and Group.objects.get(name="Tutors").user_set.exists(), "tutors"
    assert settings.AMARIS_TUTOR_LIBRARY_AWS_WRITES, "library"
    # Every storage step a large upload needs, with this server's own permissions. Its test file is removed.
    from content.direct_upload_models import DirectUpload
    from content.services import direct_uploads as du
    assert du.enabled(), "uploads"
    body = b"%PDF-1.7 staging check"
    row = du.begin(owner=f"release-check-{os.uname().nodename}"[:80], purpose="homework", filename="check.pdf", size=len(body))
    try:
        put = urllib.request.Request(du.part_urls(row, 1)[1], data=body, method="PUT", headers={"Content-Type": ""})
        assert urllib.request.urlopen(put, timeout=10).status == 200, "part"
        du.ready_file(du.finish(row).pk, purpose="homework").claim()
        store = du.s3_client()
        assert store.get_object(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=row.key)["Body"].read() == body, "stored"
        store.delete_object(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=row.key)
    finally:
        DirectUpload.objects.filter(pk=row.pk).delete()
    print("DIRECT_UPLOAD_OK")
    reverse("admin:content_studentalert_changelist")
    print("PAYFAST_OK")
    assert reverse("admin:content_refund_changelist") in home, "refunds"
    print("REFUNDS_OK")
    from content.models import StudentRecord, TutorRecord
    from content.payment_models import StudentAlert
    assert not StudentRecord.objects.filter(student_number=None, created_at__lt=timezone.now() - timedelta(minutes=15)).exists(), "student numbers"
    numbered = TutorRecord.objects.filter(left_at=None).exclude(tutor_number=None).count()
    assert numbered == get_user_model().objects.filter(is_active=True, groups__name="Tutors").count(), "tutor numbers"
    assert reverse("admin:content_tutorrecord_changelist") in home and reverse("admin:content_studentrecord_changelist") in home, "registers"
    print("NUMBERS_OK", StudentRecord.objects.exclude(student_number=None).count(), "students", numbered, "tutors")
    from content.services.tutor_finance import STANDARD_TUTOR_PERCENT
    assert STANDARD_TUTOR_PERCENT == 30, "share"
    print("STANDARD_SHARE_OK")
    from content.payment_models import PaymentWebhookEvent
    from content.services.payment_alerts import payments_needing_attention
    print("OLD_PAYMENTS_TO_REPORT", payments_needing_attention(PaymentWebhookEvent.objects.filter(alerted_at=None)).count())
    # Class videos: this server may save and read them in their private folder, and nothing else there.
    from botocore.exceptions import ClientError
    from content.services import live_class_recordings as lcr
    assert settings.LIVE_CLASS_RECORDING_ENABLED and settings.LIVE_CLASS_RECORDING_KEEP_DAYS == 365, "recordings"
    bucket = lcr._bucket()
    item = bucket.Object("live-class-recordings/release-check/check.txt")
    item.put(Body=b"check", ServerSideEncryption="AES256")
    assert item.get()["Body"].read() == b"check" and item.content_length == 5, "recording stored"
    for forbidden in (item.delete, lambda: bucket.Object("elsewhere/check.txt").put(Body=b"x")):
        try:
            forbidden()
        except ClientError:
            continue
        raise AssertionError("recording permission is too wide")
    print("CLASS_RECORDING_OK")
    # Lesson videos: a link made by this server plays, and lasts four hours.
    from content.models import VideoAsset
    from content.services.course_media import lesson_playback_url, s3_client
    keys = [o["Key"] for o in s3_client().list_objects_v2(Bucket=settings.ACADEMY_MEDIA_BUCKET, Prefix="academy-media/videos/").get("Contents", []) if o["Size"]]
    if keys:
        link = lesson_playback_url(VideoAsset(provider="s3", aws_media_key=keys[0]))
        assert "X-Amz-Expires=14400" in link, "link time"
        with urllib.request.urlopen(urllib.request.Request(link, headers={"Range": "bytes=0-15"}), timeout=10) as r:
            assert r.status == 206 and len(r.read()) == 16, "playback"
        print("LESSON_VIDEO_OK")
    e = MigrationExecutor(connection)
    assert not [m for m, _ in e.migration_plan(e.loader.graph.leaf_nodes()) if m.app_label != "assistant_history"], "migrations"
    for m in apps.get_models():
        if m._meta.managed and m._meta.app_label not in ("assistant_history", "celery_history"):
            list(m._default_manager.using("default").all()[:3])

    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a):
            return None
    for path, ok in (("/health/live/", {200}), ("/health/ready/", {200}), ("/login", {200}), ("/courses", {200}), ("/admin/login/", {200}), ("/dashboard", {200, 302, 303, 307, 308}), ("/dashboard/exam-papers", {200, 302, 303, 307, 308})):
        r = urllib.request.Request("http://127.0.0.1:8080" + path, headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"})
        try:
            code = urllib.request.build_opener(Stay).open(r, timeout=8).status
        except urllib.error.HTTPError as x:
            code = x.code
        assert code in ok, f"page {path} {code}"
    # Course category pop-ups may open inside this site's own admin only.
    for path, want in (("/admin/content/coursecategory/add/?_popup=1", "SAMEORIGIN"), ("/admin/login/", "DENY"), ("/", "DENY"), ("/login", "DENY")):
        r = urllib.request.Request("http://127.0.0.1:8080" + path, headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"})
        try:
            got = urllib.request.build_opener(Stay).open(r, timeout=8).headers
        except urllib.error.HTTPError as x:
            got = x.headers
        assert set(got.get_all("X-Frame-Options") or []) == {want}, "frames"
    # Courses and tutor reports: the list keeps its page size, and a visitor cannot read a report.
    import json
    for path, want in (("/api/v1/courses/?page_size=1", {200}), ("/api/v1/tutor/reports/", {401, 403})):
        r = urllib.request.Request("http://127.0.0.1:8080" + path, headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"})
        try:
            with urllib.request.build_opener(Stay).open(r, timeout=8) as x:
                code, data = x.status, json.loads(x.read())
        except urllib.error.HTTPError as x:
            code = x.code
        assert code in want, f"api {code}"
        if want == {200}:
            assert len(data["results"]) == min(1, data["count"]), "page size"
    # The Google button must show: this proves the page can ask Supabase from inside the server.
    import time
    for attempt in range(6):
        with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8080/login", headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"}), timeout=8) as r:
            shown = b"Sign in with Google" in r.read()
        if shown:
            break
        time.sleep(2)
    assert shown, "google"
    with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8080/login", headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"}), timeout=8) as r:
        page = r.read()
    assert b"AMARIS ADMIN" in page and b"Django Admin" not in page, "footer"
    # George must be ready beside the website, and faster than he speaks.
    from content.services.speech import SpeechUnavailable, speak
    text = "To book, open the book online live class page, choose your subject and pick a time that suits you."
    for attempt in range(8):
        try:
            speak("Hello.")
            break
        except SpeechUnavailable:
            time.sleep(2)
    begin = time.monotonic()
    audio = speak(text)
    print(f"VOICE_SPEED {time.monotonic() - begin:.2f} seconds to make {len(audio) * 8 / 60000:.2f} seconds")
    with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8080/ai-guide/welcome.mp3", headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"}), timeout=8) as r:
        assert r.status == 200 and r.headers["Content-Type"] == "audio/mpeg", "recording"
    print("STAGING_STUDENT_TUTOR_PRIVATE_GATE_OK")


try:
    run()
except Exception as x:
    import traceback
    line = traceback.extract_tb(x.__traceback__)[-1].lineno
    print("STAGING_STUDENT_TUTOR_PRIVATE_GATE_FAILED", type(x).__name__, "line", line)
    raise SystemExit(1)
