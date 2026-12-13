"""Install loopback-only test hooks; no external provider, mail recipient, or AWS service is used."""
import os
import re
import sys
from pathlib import Path


def _guard():
    assert os.environ.get("AMARIS_E2E_CORRECTION_WORKER") == "1"
    assert os.environ["DATABASE_URL"] == "postgresql://amaris:isolated-only@127.0.0.1:5432/amaris"
    assert os.environ["AMARIS_MATH_TUTOR_API_KEY"] == "no-provider-synthetic-fixture"
    assert os.environ["AMARIS_MATH_TUTOR_S3_BUCKET"] == "classroom-fixture-only"
    if real_broker():
        assert os.environ["CELERY_BROKER_URL"] == "redis://127.0.0.1:6379/11"
        assert os.environ["CELERY_RESULT_BACKEND"] == "redis://127.0.0.1:6379/12"
        assert os.environ["EMAIL_BACKEND"] == "django.core.mail.backends.smtp.EmailBackend"
        assert os.environ["EMAIL_HOST"] == "127.0.0.1" and os.environ["EMAIL_PORT"] == "8025"
        assert os.environ["EMAIL_USE_TLS"] == "false" and os.environ["EMAIL_USE_SSL"] == "false"
        assert not any(os.environ.get(k) for k in ("OPENAI_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_SESSION_TOKEN",
                                                   "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD", "GMAIL_APP_PASSWORD"))
    else:
        assert os.environ["EMAIL_BACKEND"] == "django.core.mail.backends.locmem.EmailBackend"


def real_broker():
    return os.environ.get("AMARIS_E2E_REAL_BROKER_SMTP") == "1"


def fixture_root():
    return Path("/tmp/amaris-verified-correction-browser")


def install_worker(learner_id):
    """Execute the real task after the synthetic learner reloads the queued job."""
    _guard()
    from concurrent.futures import ThreadPoolExecutor
    import base64
    from hashlib import sha256
    from datetime import timedelta
    import time

    from django.contrib.auth import get_user_model
    from django.core import mail
    from django.db import close_old_connections
    from django.utils import timezone
    from uuid import uuid4
    from content import math_correction_tasks, math_tutor_realtime, math_tutor_vault
    from content.math_tutor_assets import MathTutorGeneration
    from content.math_correction_notifications import drain_correction_ready_notices
    from content.math_correction_notification_models import MathCorrectionReadyNotice
    from content.math_correction_tasks import render_verified_correction
    from content.math_guardian_models import MathTutorGuardianAuthorization
    from content.models import StudentRecord
    from content.test_math_correction_quality import fixture_audio

    root = fixture_root()
    root.mkdir(exist_ok=True)
    reviewer = get_user_model().objects.create_superuser(username="synthetic-correction-reviewer",
        email="reviewer@example.test", password=None)
    now = timezone.now()
    for learner in StudentRecord.objects.filter(supabase_user_id=learner_id):
        MathTutorGuardianAuthorization.objects.create(student=learner, email="guardian@example.test",
            correction_notices_allowed=True, basis=MathTutorGuardianAuthorization.Basis.MINOR,
            reviewed_by=reviewer, reviewed_at=now, expires_at=now+timedelta(days=2), evidence_ref=uuid4())
        break

    if real_broker():
        # Django must publish to Redis itself. A separate worker consumes both real queues.
        return

    pool = ThreadPoolExecutor(max_workers=1)
    install_fixture_adapters()

    def run(pk):
        close_old_connections()
        try:
            deadline = time.monotonic()+90
            while not (root/"resume.checked").is_file() and time.monotonic()<deadline:
                time.sleep(.2)
            assert (root/"resume.checked").is_file(), "Queued status was not verified before release"
            task_result=render_verified_correction.apply(args=(pk,), throw=False)
            current=MathTutorGeneration.objects.get(pk=pk)
            print("FIXTURE_REAL_RENDER_COMPLETED",task_result.state,current.stage,current.render_attempts,flush=True)
            assert current.stage=="ready","Worker did not make a verified correction ready"
            notices = MathCorrectionReadyNotice.objects.filter(asset__generation_id=pk)
            assert set(notices.values_list("audience",flat=True))=={"student","guardian","admin"}
            asset_id = notices.first().asset_id
            assert drain_correction_ready_notices(asset_id=asset_id)==3
            assert len(mail.outbox)==3 and all(not m.attachments and len(m.to)==1 for m in mail.outbox)
            (root/"notices.checked").touch()
        except Exception as exc:
            print("FIXTURE_REAL_WORKER_FAILURE",type(exc).__name__,flush=True)
            (root/"worker.failure").write_text(type(exc).__name__)
            raise
        finally:
            close_old_connections()

    def schedule(args,**_):
        return pool.submit(run,args[0])

    render_verified_correction.apply_async = schedule
    from content import math_correction_notifications as notices
    notices._submit=lambda *a,**k: None


def install_fixture_adapters():
    import base64
    from hashlib import sha256
    from content import math_correction_tasks, math_tutor_realtime, math_tutor_vault
    from content.test_math_correction_quality import fixture_audio

    def speech(**kwargs):
        expected = kwargs["text"]
        assert kwargs["transcript_validator"](expected)
        assert not kwargs["transcript_validator"](expected+" An unrelated answer is ninety nine.")
        return fixture_audio()

    math_tutor_realtime.realtime_narration = speech
    original_render=math_correction_tasks._render
    original_storage=math_tutor_vault.s3

    class CheckedLoopbackStorage:
        """Moto omits persisted SHA256 from HeadObject. Compute it from stored bytes."""
        def __init__(self, client):
            assert client.meta.endpoint_url == "http://127.0.0.1:3004"
            self.client=client

        def __getattr__(self, key):
            return getattr(self.client,key)

        def head_object(self, **kwargs):
            result=self.client.head_object(**kwargs)
            if kwargs.get("ChecksumMode")=="ENABLED":
                response=self.client.get_object(Bucket=kwargs["Bucket"], Key=kwargs["Key"])
                try:
                    image=response["Body"].read(32*1024*1024+1)
                finally:
                    response["Body"].close()
                assert len(image)<=32*1024*1024 and len(image)==result["ContentLength"]
                actual=base64.b64encode(sha256(image).digest()).decode()
                if result.get("ChecksumSHA256") is not None:
                    assert result["ChecksumSHA256"]==actual
                else:
                    result["ChecksumSHA256"]=actual
                print("FIXTURE_STORED_MP4_CHECKSUM_COMPUTED_FROM_BYTES",flush=True)
            return result

    if real_broker():
        import boto3
        from botocore.config import Config
        def original_storage():
            return boto3.client("s3", endpoint_url="http://127.0.0.1:3004", region_name="us-east-1",
                                aws_access_key_id="fixture", aws_secret_access_key="fixture",
                                config=Config(s3={"addressing_style":"path"}, proxies={}))
    math_tutor_vault.s3=lambda:CheckedLoopbackStorage(original_storage())

    def diagnosed_render(row):
        print("FIXTURE_REAL_RENDER_STARTED", row.stage, flush=True)
        try:
            return original_render(row)
        except Exception as exc:
            response=getattr(exc,"response",{})
            code=response.get("Error",{}).get("Code","") if isinstance(response,dict) else ""
            tag=str(exc) if str(exc) in {
                "storage_did_not_verify","activity_changed","wrong_activity","not_entitled","claim_lost",
            } else ""
            print("FIXTURE_REAL_RENDER_FAILURE",type(exc).__name__,code,tag,flush=True)
            raise

    math_correction_tasks._render=diagnosed_render


def run_celery():
    import time
    import django
    _guard()
    assert real_broker()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
    django.setup()
    from amaris_cms.celery import app
    from content import math_correction_tasks, math_correction_notifications
    install_fixture_adapters()
    old_claim=math_correction_tasks._claim

    def gated_claim(pk):
        deadline=time.monotonic()+90
        while not (fixture_root()/"resume.checked").exists() and time.monotonic()<deadline:
            time.sleep(.10)
        assert (fixture_root()/"resume.checked").exists(), "Browser did not confirm queued state after reload"
        return old_claim(pk)

    math_correction_tasks._claim=gated_claim
    assert not app.conf.task_always_eager
    assert render_task_name() in app.tasks
    assert math_correction_notifications.deliver_correction_ready_notices.name in app.tasks
    app.worker_main(["worker","--pool=solo","--concurrency=1","--queues=default,notifications",
                     "--loglevel=INFO","--without-gossip","--without-mingle","--without-heartbeat",
                     "--hostname=ai-classroom-fixture@localhost"])


def render_task_name():
    return "content.math_correction_tasks.render_verified_correction"


def run_mailbox():
    import asyncio
    from email import policy
    from email.parser import BytesParser
    from aiosmtpd.controller import Controller

    _guard()
    assert real_broker()
    folder=fixture_root()/"mail"
    folder.mkdir(parents=True,exist_ok=True)
    recipients={
        "classroom-owner@example.test": "Your Amaris correction video is ready",
        "guardian@example.test": "An Amaris learning update is ready",
        "admin@example.test": "An Amaris AI Tutor correction video is ready",
    }

    class Mailbox:
        async def handle_RCPT(self, server, session, envelope, address, options):
            if address not in recipients or envelope.rcpt_tos:
                return "550 Only one synthetic recipient is allowed"
            envelope.rcpt_tos.append(address)
            return "250 Synthetic mailbox accepted"

        async def handle_DATA(self, server, session, envelope):
            if len(envelope.rcpt_tos)!=1:
                return "550 A single synthetic recipient is required"
            rcpt=envelope.rcpt_tos[0]
            msg=BytesParser(policy=policy.default).parsebytes(envelope.original_content)
            html=msg.get_body(preferencelist=("html",))
            text=msg.get_body(preferencelist=("plain",))
            if (str(msg.get("To"))!=rcpt or str(msg.get("Subject"))!=recipients[rcpt] or
                not msg.get("Message-ID") or html is None or text is None or list(msg.iter_attachments()) or
                "Amaris Mathematics Academy" not in html.get_content() or
                "Address:" not in html.get_content() or "<img" not in html.get_content()):
                return "550 Missing or invalid Amaris letterhead or addressing"
            if "/vault/" in html.get_content():
                return "550 Do not disclose private video or marks"
            with (folder/rcpt).open("a",encoding="utf-8") as receipt:
                receipt.write(str(msg["Message-ID"])+"\n")
            print("LOOPBACK_SMTP_ACCEPTED",rcpt,flush=True)
            return "250 Synthetic mailbox stored message"

    controller=Controller(Mailbox(),hostname="127.0.0.1",port=8025,ready_timeout=6)
    controller.start()
    print("LOOPBACK_SMTP_READY",flush=True)
    try:
        asyncio.run(asyncio.sleep(1200))
    finally:
        controller.stop()


def assert_smtp_for_asset(asset_id):
    import django
    if not real_broker():
        return (fixture_root()/"notices.checked").is_file()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
    django.setup()
    from content.math_correction_notification_models import MathCorrectionReadyNotice as Notice
    from concurrent.futures import ThreadPoolExecutor
    from django.db import connections

    def persisted_receipts():
        # The sync Playwright driver owns an asyncio loop on this thread.
        # Keep receipt queries on a normal Django thread, not an async-unsafe override.
        try:
            return list(Notice.objects.filter(asset_id=asset_id).values_list("pk","audience","state"))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        rows=pool.submit(persisted_receipts).result(timeout=8)
    if len(rows)!=3 or not all(state==Notice.State.SENT for _,_,state in rows):
        return False
    addresses={"student":"classroom-owner@example.test","guardian":"guardian@example.test","admin":"admin@example.test"}
    assert set(addresses)=={audience for _,audience,_ in rows}
    for pk,audience,_ in rows:
        path=fixture_root()/"mail"/addresses[audience]
        assert path.read_text().splitlines()==[f"<{pk}@academy.example.test>"]
    print("PASS real Celery notification job and three letterhead messages in isolated SMTP mailboxes")
    return True


def assert_worker_journey(page, owner, peer, visitor, base, activity, prefix):
    from datetime import datetime
    import json
    from playwright.sync_api import expect
    from urllib.request import urlopen
    from urllib.parse import urljoin
    from zoneinfo import ZoneInfo

    _guard()
    root = fixture_root()
    no_browser_render = []
    page.on("request", lambda r: no_browser_render.append(r.url)
        if r.url == prefix+"/narration" or (r.url.startswith(prefix+"/vault") and r.method in ("POST","PUT")) else None)
    with page.expect_response(lambda r:r.url==prefix+"/generation" and r.request.method=="POST") as queued:
        page.get_by_role("button", name="Create and save narrated lesson").click()
    status=queued.value.status
    assert status in (201,202), (status, "redirect" if 300<=status<400 else "generation rejected")
    assert queued.value.json()["mode"] == "verified_correction"
    assert queued.value.request.post_data_json["require_verified_correction"] is True
    screen = page.locator("[data-video-stage]")
    expect(screen).to_have_attribute("data-video-stage", "queued")
    expect(page.get_by_role("progressbar", name="Correction video in progress")).to_be_visible()
    page.reload(wait_until="domcontentloaded")
    page.get_by_role("region",name="Your recent correction videos").get_by_role("button",name="Track correction video").click()
    expect(screen).to_have_attribute("data-video-stage","queued")
    assert not (root/"worker.failure").is_file()
    (root/"resume.checked").touch()
    for _ in range(160):
        assert not (root/"worker.failure").exists(),"Real fixture worker failed; see server-side diagnostic"
        if screen.get_attribute("data-video-stage",timeout=3000)=="ready":
            break
        page.wait_for_timeout(500)
    expect(screen).to_have_attribute("data-video-stage","ready",timeout=1_000)
    history = owner.request.get(prefix+"/activities").json()["history"]
    row, = [x for x in history if x["id"]==activity]
    asset_id = row["workflow"]["correction_video_asset_id"]
    assert asset_id and row["workflow"]["correction_video_status"]=="ready"
    page.get_by_role("button",name="Watch this correction video privately").click()
    video = page.locator("video")
    expect(video).to_have_attribute("src",f"/dashboard/ai-math-tutor/vault/{asset_id}/watch")
    page.wait_for_function("document.querySelector('video')?.readyState >= 2",timeout=20_000)
    watched = urljoin(base,video.get_attribute("src"))
    part = owner.request.get(watched,headers={"Range":"bytes=0-15"})
    assert part.status==206 and part.body()[4:8]==b"ftyp"
    assert not part.headers.get("location") and "no-store" in part.headers.get("cache-control","")
    assert peer.request.get(watched,headers={"Range":"bytes=0-15"}).status==404
    assert visitor.request.get(watched,max_redirects=0).status in (401,403,302,307)
    peer_rows = peer.request.get(prefix+"/activities").json()["history"]
    assert not any(r["id"]==activity for r in peer_rows)
    assert owner.request.get(prefix+"/generation").json()["videos_remaining"]==4
    assert not no_browser_render
    for _ in range(20):
        if assert_smtp_for_asset(asset_id):
            break
        page.wait_for_timeout(250)
    else:
        raise AssertionError("The three synthetic readiness notices did not pass")
    print("PASS actual Django history, trusted FFmpeg renderer, browser resume, private MP4 and three synthetic notices")

    vault = prefix + "/vault"
    endpoint = vault + "/" + asset_id
    item, = [entry for entry in owner.request.get(vault + "?kind=lesson").json()["items"] if entry["id"] == asset_id]
    when = datetime.fromisoformat(item["created_at"]).astimezone(ZoneInfo("Africa/Johannesburg"))
    shelf = page.get_by_role("region", name="Saved videos")
    shelf.get_by_role("searchbox", name="Search by topic").fill("zz-no-such-lesson")
    shelf.get_by_role("button", name="Search", exact=True).click()
    expect(shelf.get_by_text("No videos match this search.")).to_be_visible()
    shelf.get_by_role("searchbox", name="Search by topic").fill(item["topic"].upper())
    shelf.get_by_label("Video date").fill(when.date().isoformat())
    shelf.get_by_role("button", name="Search", exact=True).click()
    card = shelf.get_by_role("article").filter(has=page.get_by_role("heading", name=item["topic"], exact=True))
    expect(card).to_have_count(1)
    expect(card.get_by_text(when.strftime("%H:%M SAST"), exact=True)).to_be_visible()
    expect(card.get_by_role("heading",level=5)).to_have_count(1)
    expect(card.get_by_role("button", name="Watch privately")).to_be_visible()
    expect(shelf.get_by_role("button", name="Delete video")).to_have_count(0)
    assert owner.request.delete(endpoint, headers={"Origin": base}).status in (404, 405)
    assert owner.request.get(watched, headers={"Range": "bytes=0-15"}).status == 206
    current = owner.request.get(vault + "?kind=lesson").json()["items"]
    assert any(entry["id"] == asset_id for entry in current)
    print("PASS private video search by topic/date, SAST time, student deletion unavailable, and playback preserved")

    controls = page.get_by_role("region", name="Lesson playback controls")
    clock = controls.get_by_role("progressbar", name="Video playback progress")
    new_lessons = []
    page.on("request", lambda r: new_lessons.append(r.url) if r.url == prefix+"/generation" and r.method == "POST" else None)
    expect(clock).to_be_visible()
    assert float(clock.get_attribute("max")) > 1
    expect(clock).to_have_attribute("aria-valuetext", re.compile(r"0:00 of [0-9]+:[0-9]{2}"))
    controls.get_by_role("button", name="Start video").click()
    stop = controls.get_by_role("button", name="Stop video")
    expect(stop).to_be_visible()
    page.wait_for_function("document.querySelector('video').currentTime >= 0.25")
    stop.click()
    expect(controls.get_by_role("button", name="Start video")).to_be_visible()
    position = video.evaluate("media => { if (!media.paused) throw Error('not paused'); return media.currentTime; }")
    assert position >= 0.25
    controls.get_by_role("button", name="Start video").click()
    expect(stop).to_be_visible()
    page.wait_for_function("previous => document.querySelector('video').currentTime > previous + 0.1", arg=position)
    stop.click()
    expect(controls.get_by_text("Replays this visit: 0", exact=True)).to_be_visible()
    print("PASS Start and Stop control actual private playback, retain position and resume without replay")
    meter_selector = 'progress[aria-label="Video playback progress"]'
    video.evaluate("media => { media.currentTime = media.duration * 0.65; }")
    page.wait_for_function("""selector => {
        const meter = document.querySelector(selector);
        return meter.value > 0.5 * meter.max;
    }""", arg=meter_selector)
    controls.get_by_role("button", name="Replay from start").click()
    expect(controls.get_by_text("Replays this visit: 1", exact=True)).to_be_visible()
    page.wait_for_function("""selector => {
        const meter = document.querySelector(selector);
        return meter.value < 0.3 * meter.max;
    }""", arg=meter_selector)
    video.evaluate("media => media.pause()")

    repeat = controls.get_by_role("checkbox", name="Repeat automatically")
    expect(repeat).not_to_be_checked()
    repeat.check()
    video.evaluate("""async media => {
        media.currentTime = media.duration - 0.25;
        await media.play();
    }""")
    expect(controls.get_by_text("Replays this visit: 2", exact=True)).to_be_visible(timeout=15_000)
    repeat.uncheck()
    video.evaluate("""async media => {
        media.currentTime = media.duration - 0.25;
        await media.play();
    }""")
    page.wait_for_function("document.querySelector('video').ended")
    expect(controls.get_by_text("Replays this visit: 2", exact=True)).to_be_visible()
    assert not new_lessons, "Replay must not ask for another generation."
    # Check the durable allowance at its source. The local Next proxy can
    # briefly return 503 while the player is closing range requests.
    with urlopen("http://127.0.0.1:3002/fixture/sessions", timeout=3) as response:
        session = json.load(response)[0]
    quota = owner.request.get("http://127.0.0.1:3001/api/v1/student/math-tutor/",
                              headers={"Authorization": "Bearer " + session["access_token"]})
    assert quota.status == 200 and quota.json()["videos_remaining"] == 4
    assert "nodownload" in video.get_attribute("controlslist")
    assert page.get_by_role("link", name="Download lesson", exact=True).count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    print("PASS actual media duration, seek progress, replay, optional repeat, stable quota and watch-only controls")


def main():
    web = Path(sys.argv[1])
    boot = web/"frontend/e2e/math_classroom_fullstack_boot.py"
    browser = web/"frontend/e2e/math_classroom_fullstack.py"
    source = boot.read_text()
    anchor = '    try:\n        uvicorn.run(app,host="127.0.0.1",port=3001,'
    assert source.count(anchor)==1
    boot.write_text(source.replace(anchor, '    from verified_correction_browser import install_worker\n'
                                  '    install_worker(sessions[0]["user"]["id"])\n'+anchor))
    source = browser.read_text()
    marker = '        if os.environ.get("AMARIS_E2E_CORRECTION_PROGRESS") == "1":'
    assert source.count(marker)==1
    browser.write_text(source.replace(marker,
        '        from verified_correction_browser import assert_worker_journey\n'
        '        assert_worker_journey(page, owner, peer, visitor, BASE, info.json()["activity"]["id"], PATH)\n'
        '        if RELEASE: release_extra(page, owner, peer, visitor)\n'
        '        browser.close()\n'
        '        return\n'+marker))


if __name__ == "__main__":
    if sys.argv[1:] == ["--mailbox"]:
        run_mailbox()
    elif sys.argv[1:] == ["--celery-worker"]:
        run_celery()
    else:
        main()
