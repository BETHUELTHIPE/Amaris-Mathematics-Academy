"""Install loopback-only test hooks; no external provider, SMTP, or AWS is used."""
import os
import sys
from pathlib import Path


def _guard():
    assert os.environ.get("AMARIS_E2E_CORRECTION_WORKER") == "1"
    assert os.environ["DATABASE_URL"] == "postgresql://amaris:isolated-only@127.0.0.1:5432/amaris"
    assert os.environ["AMARIS_MATH_TUTOR_API_KEY"] == "no-provider-synthetic-fixture"
    assert os.environ["AMARIS_MATH_TUTOR_S3_BUCKET"] == "classroom-fixture-only"
    assert os.environ["EMAIL_BACKEND"] == "django.core.mail.backends.locmem.EmailBackend"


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

    def speech(**kwargs):
        expected = kwargs["text"]
        assert kwargs["transcript_validator"](expected)
        assert not kwargs["transcript_validator"](expected+" An unrelated answer is ninety nine.")
        return fixture_audio()

    math_tutor_realtime.realtime_narration = speech
    pool = ThreadPoolExecutor(max_workers=1)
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
    # The fixture drains the real persisted batch above, never its broker or SMTP.
    from content import math_correction_notifications as notices
    notices._submit=lambda *a,**k: None


def assert_worker_journey(page, owner, peer, visitor, base, activity, prefix):
    from playwright.sync_api import expect
    from urllib.parse import urljoin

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
        if (root/"notices.checked").is_file():
            break
        page.wait_for_timeout(250)
    assert (root/"notices.checked").is_file(), "The three synthetic readiness notices did not pass"
    print("PASS actual Django history, trusted FFmpeg renderer, browser resume, private MP4 and three synthetic notices")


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
    main()
