"""Chromium -> actual Next routes -> Django/PostgreSQL/Redis/S3 protocol (fixture provider)."""
from __future__ import annotations

import base64
import io
import json
import os
import re
from pathlib import Path
from urllib.parse import urljoin
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import boto3
from botocore.config import Config
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader
from playwright.sync_api import expect, sync_playwright

BASE="http://127.0.0.1:3000"
PATH=BASE+"/dashboard/ai-math-tutor"
STATE=Path("/tmp/amaris-classroom-flow-reads.json")
RELEASE=os.environ.get("AMARIS_E2E_RELEASE")=="1"
WIDTH=int(os.environ.get("AMARIS_E2E_VIEWPORT","390"))
PROGRESS=os.environ.get("AMARIS_E2E_PROGRESS")=="1"
NCV=os.environ.get("AMARIS_E2E_NCV")=="1"

def picture(answers):
    img=Image.new("RGB",(620,700),"white")
    d=ImageDraw.Draw(img)
    for i,val in enumerate(answers,1):
        d.text((52,60 + i*82),f"{i}:   {val}",fill="black",font=ImageFont.load_default(size=38))
    b=io.BytesIO()
    img.save(b,"JPEG")
    return b.getvalue()

def authenticate(context, session):
    token="base64-"+base64.urlsafe_b64encode(json.dumps(session,separators=(",",":")).encode()).decode().rstrip("=")
    context.add_cookies([{"name":"sb-127-auth-token","value":token,"url":BASE,"httpOnly":True,"sameSite":"Lax"}])

def open_history(page):
    summary = page.locator("summary").filter(has_text="Your recent activities and marks")
    retry = page.get_by_role("button",name="Retry loading activities")
    summary.or_(retry).first.wait_for()
    if retry.is_visible():
        retry.click()
    summary.click()

def release_extra(page, audit, peer, visitor):
    from reportlab.pdfgen.canvas import Canvas

    # Real guardian gateway and Django owner storage, no bypassed browser responses.
    guardian = PATH + "/guardian"
    field = page.get_by_label("Parent or guardian email")
    field.fill("qa-guardian@example.test")
    with page.expect_response(lambda r: r.url==guardian and r.request.method=="PUT") as saved:
        page.get_by_role("button",name="Save contact").click()
    assert saved.value.status == 200 and saved.value.json()["status"] == "pending_review"
    assert set(saved.value.json()) == {"email", "status"}
    assert "no-store" in saved.value.headers["cache-control"]
    assert peer.request.get(guardian).json() == {"status":"not_set","email":None}
    assert visitor.request.get(guardian,max_redirects=0).status == 401
    persisted = audit.request.get(guardian)
    assert persisted.json()["email"] == "qa-guardian@example.test"
    with page.expect_response(lambda r: r.url==guardian and r.request.method=="DELETE") as deleted:
        page.get_by_role("button",name="Remove contact").click()
    assert deleted.value.status == 204
    expect(field).to_have_value("")
    assert audit.request.get(guardian).json() == {"status":"not_set","email":None}
    print("PASS browser guardian nomination persists privately, is not authorization, and can be revoked")

    # Only the chosen PDF page may reach even the synthetic inference adapter.
    buffer = io.BytesIO()
    original = Canvas(buffer)
    for content in ["Private cover, never send", "Solve 3x + 2 = 17", "Private appendix, never send"]:
        original.drawString(72,720,content)
        original.showPage()
    original.save()
    solver = page.get_by_role("region", name="What are you working on?")
    solver.get_by_label("Grade or level").select_option("grade-10")
    page.get_by_label("Upload handwritten work, a photo or a PDF").set_input_files(
        {"name":"synthetic-release-worksheet.pdf","mimeType":"application/pdf","buffer":buffer.getvalue()})
    topic = solver.get_by_label("Topic",exact=True)
    expect(topic).to_have_value("")
    expect(solver.get_by_text("Enter the maths topic covered in this file.")).to_be_visible()
    assert topic.evaluate("element => !element.checkValidity()")
    topic.fill("  Linear   equations  ")
    page.get_by_label("First page").fill("2")
    page.get_by_label("Last page").fill("2")
    with page.expect_response(lambda r: r.url==PATH+"/solve" and r.request.method=="POST") as solved:
        page.get_by_role("button",name="Solve step by step").click()
    assert solved.value.status == 200, (solved.value.status,solved.value.text()[:200])
    assert solved.value.request.post_data_json["topic"] == "Linear equations"
    assert solved.value.json()["pages"] == [2,2,3]
    expect(page.get_by_role("heading",name="Solve 3x + 2 = 17")).to_be_visible()
    private = audit.request.get(PATH+"/vault")
    assert private.status == 200
    pdfs = [item for item in private.json()["items"] if item["mime"]=="application/pdf"]
    assert len(pdfs) == 1 and pdfs[0]["topic"] == "Linear equations"
    assert peer.request.get(PATH+"/vault").json()["items"] == []
    page.reload(wait_until="domcontentloaded")
    page.locator('[data-ready="true"]').wait_for()
    page.get_by_label("Use work from my private library").select_option(pdfs[0]["id"])
    expect(topic).to_have_value("Linear equations")
    expect(topic).not_to_be_editable()
    page.get_by_label("Upload handwritten work, a photo or a PDF").set_input_files(
        {"name":"replacement-worksheet.pdf","mimeType":"application/pdf","buffer":buffer.getvalue()})
    expect(topic).to_have_value("")
    expect(topic).to_be_editable()
    print("PASS student-entered topic required, saved with private PDF, restored after reload, and cleared for different work; only selected page reached model fixture")


def correction_progress(page, activity_id):
    """Use fixture-owned durable job status; no actual renderer or notification."""
    generation_id = "d1ee6dbf-e23e-485c-b751-c13f83c87158"
    asset_id = "9c8ac6ea-cbd3-4fa2-8938-b575a8ebf05f"
    unrelated_id = "13c39059-b64c-41f5-b4cc-a31e7378ac43"
    server = {"stage": "not_requested", "requests": 0, "enabled": False}
    browser_render_requests = []
    page.on("request", lambda r: browser_render_requests.append(r.method)
        if r.url == PATH+"/narration" or (r.url.startswith(PATH+"/vault") and r.method in ("POST","PUT")) else None)

    def status(row):
        if row.get("id") == activity_id:
            workflow = row.setdefault("workflow", {})
            workflow["correction_video_status"] = server["stage"]
            workflow["correction_video_asset_id"] = asset_id if server["stage"] == "ready" else None
            workflow["correction_video_ready"] = server["stage"] == "ready"
            workflow["correction_video_requested"] = server["stage"] != "not_requested"
        return row

    def history(route):
        if route.request.method != "GET":
            route.continue_()
            return
        res = route.fetch()
        value = res.json()
        if res.ok:
            value["verified_correction_enabled"] = server["enabled"]
            value["history"] = [status(row) for row in value["history"]]
            value["history"].insert(0, {
                **value["history"][0], "id": unrelated_id,
                "workflow": {"correction_video_status":"ready","correction_video_asset_id":unrelated_id},
            })
        route.fulfill(response=res, json=value)

    def corrections(route):
        res = route.fetch()
        value = res.json()
        if res.ok:
            status(value["activity"])
        route.fulfill(response=res, json=value)

    def reserve(route):
        if route.request.method != "POST":
            route.continue_()
            return
        assert route.request.post_data_json["require_verified_correction"] is True
        server["requests"] += 1
        server["stage"] = "queued"
        route.fulfill(status=202, json={
            "mode":"verified_correction","generation_id":generation_id,"videos_limit":5,
            "videos_remaining":5-server["requests"],
        })

    page.route(PATH+"/generation", reserve)
    page.route(PATH+"/activities", history)
    page.route(PATH+"/activities/corrections", corrections)

    def open_for_creation():
        page.reload(wait_until="domcontentloaded")
        open_history(page)
        row = page.locator("details li").filter(has_text="3/5").last
        row.get_by_role("button",name="Review corrections").click()
        page.get_by_role("button",name="Explain where I made mistakes").click()

    open_for_creation()
    expect(page.get_by_text("New verified correction videos are unavailable right now.",exact=False)).to_be_visible()
    assert page.get_by_role("button",name="Create and save narrated lesson").count() == 0
    assert server["requests"] == 0, "the old backend must not consume a legacy entitlement"

    server["enabled"] = True
    open_for_creation()
    page.get_by_role("button",name="Create and save narrated lesson").click()
    screen = page.locator("[data-video-stage]")
    expect(screen).to_have_attribute("data-video-stage","queued")
    bar = page.get_by_role("progressbar",name="Correction video in progress")
    expect(bar).to_be_visible()
    assert bar.get_attribute("value") is None, "a queue cannot imply a completion percentage"
    assert server["requests"] == 1
    assert page.get_by_role("button",name="Watch this correction video privately").count() == 0

    server["stage"] = "checking"
    expect(screen).to_have_attribute("data-video-stage","checking",timeout=12_000)
    server["stage"] = "rendering"
    expect(screen).to_have_attribute("data-video-stage","rendering",timeout=12_000)
    server["stage"] = "verifying"
    expect(screen).to_have_attribute("data-video-stage","verifying",timeout=12_000)
    page.reload(wait_until="domcontentloaded")
    page.get_by_role("region",name="Your recent correction videos").get_by_role("button",name="Track correction video").click()
    expect(screen).to_have_attribute("data-video-stage","verifying",timeout=12_000)
    assert server["requests"] == 1, "opening the same activity must not submit another generation"
    assert page.get_by_role("button",name="Watch this correction video privately").count() == 0

    server["stage"] = "failed"
    expect(screen).to_have_attribute("data-video-stage","failed",timeout=12_000)
    expect(bar).to_have_count(0)
    page.get_by_role("button",name="Start another video (uses a lesson)").click()
    expect(screen).to_have_attribute("data-video-stage","queued",timeout=12_000)
    server["stage"] = "saving"
    expect(screen).to_have_attribute("data-video-stage","saving",timeout=12_000)
    server["stage"] = "ready"
    expect(screen).to_have_attribute("data-video-stage","ready",timeout=12_000)
    expect(bar).to_have_count(0)
    page.get_by_role("button",name="Watch this correction video privately").click()
    expect(page.locator("video")).to_have_attribute("src",f"/dashboard/ai-math-tutor/vault/{asset_id}/watch")
    assert server["requests"] == 2 and not browser_render_requests
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    page.unroute_all(behavior="wait")


def main():
    with urlopen("http://127.0.0.1:3002/fixture/sessions",timeout=3) as f:
        auth=json.load(f)
    direct=Request("http://127.0.0.1:3001/api/v1/student/math-tutor/activities/", headers={
        "Authorization":"Bearer "+auth[2]["access_token"],"Accept":"application/json"})
    try:
        with urlopen(direct,timeout=3) as r:
            assert False, ("Unpaid Django unexpectedly permitted",r.status)
    except HTTPError as e:
        assert e.code==403, (e.code,e.read(180).decode(errors="replace"))
        print("PASS unpaid denied directly by Django")
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        owner=browser.new_context(viewport={"width":WIDTH,"height":850},accept_downloads=True)
        peer=browser.new_context()
        visitor=browser.new_context()
        unpaid=browser.new_context()
        authenticate(owner,auth[0])
        authenticate(peer,auth[1])
        authenticate(unpaid,auth[2])
        access_denied=unpaid.request.get(PATH+"/activities")
        assert access_denied.status==403, (access_denied.status,access_denied.text()[:200])
        page=owner.new_page()
        page.set_default_timeout(45_000)
        page.goto(PATH,wait_until="domcontentloaded")
        assert page.url==PATH
        page.get_by_label("Which subject are you studying?").select_option("ncv-mathematics" if NCV else "caps-mathematics")
        level = page.get_by_label("What grade or level are you in?")
        topic = page.get_by_label("Which topic are we practising?")
        if NCV:
            level.select_option("3")
            expect(topic.locator('option[value="complex-number-products"]')).to_have_count(0)
        level.select_option("4" if NCV else "7")
        topic.select_option("complex-number-products" if NCV else "number-patterns")
        with page.expect_response(lambda r: r.url==PATH+"/activities" and r.request.method=="POST") as issued:
            page.get_by_role("button",name="Start timed activity").click()
        assignment=issued.value
        assert assignment.status==201, (assignment.status,assignment.text())
        exercise=assignment.json()
        questions=exercise["questions"]
        assert len(questions)==5 and all(set(q)=={"number","question"} for q in questions)
        answers=[]
        for item in questions:
            if NCV:
                a, b, c, d = map(int, re.findall(r"\d+", item["question"])[:4])
                answers.append(int((complex(a,b) * complex(c,d)).imag))
                continue
            m=re.fullmatch(r"Find term (\d+) of the pattern (\d+), (\d+), (\d+), \.\.\.",item["question"])
            assert m, item["question"]
            term,first,second,third=map(int,m.groups())
            assert second-first==third-second
            answers.append(first+(term-1)*(second-first))
        answers[-1]+=1
        answers[-2]+=1
        STATE.write_text(json.dumps(answers))
        page.get_by_label("Upload your handwritten activity").set_input_files({
            "name":"synthetic-classroom-work.jpg","mimeType":"image/jpeg","buffer":picture(answers),
        })
        with page.expect_response(lambda r: r.url==PATH+"/activities/mark" and r.request.method=="POST") as graded:
            page.get_by_role("button",name="Submit photo for marking").click()
        marked=graded.value
        assert marked.status==200, (marked.status,marked.text())
        expect(page.get_by_role("heading",name="Your score: 3/5")).to_be_visible()
        assert not marked.json()["passed"]
        if PROGRESS:
            summary = page.get_by_role("region", name="Your topic progress")
            expect(summary.get_by_text("Latest score: 3/5", exact=True)).to_be_visible()
            expect(summary.get_by_text("More practice recommended", exact=True)).to_be_visible()
            data = peer.request.get(PATH + "/activities")
            assert data.status == 200 and data.json()["progress"]["topics"] == []
            assert "no-store" in data.headers["cache-control"]
        with page.expect_response(lambda r: r.url==PATH+"/activities/corrections") as reviewed:
            page.get_by_role("button",name="Now let’s do the corrections").click()
        info=reviewed.value
        assert info.status==200 and [x["number"] for x in info.json()["mistakes"]]==[4,5]
        pdf=urljoin(BASE,page.get_by_role("link",name="Download your marked PDF").get_attribute("href"))
        doc=owner.request.get(pdf)
        assert (doc.status,doc.headers["content-type"])==(200,"application/pdf")
        assert "no-store" in doc.headers.get("cache-control","")
        text=" ".join(p.extract_text() for p in PdfReader(io.BytesIO(doc.body())).pages)
        assert "Result: 3/5" in text and "Submitted work" in text
        if NCV:
            assert "coefficient of i" in text
        assert peer.request.get(pdf).status==404
        assert visitor.request.get(pdf,max_redirects=0).status in (401,403,302,307)
        page.get_by_role("button",name="Explain where I made mistakes").click()
        expect(page.get_by_role("heading",name="Let’s clear up these mistakes")).to_be_visible()
        if os.environ.get("AMARIS_E2E_CORRECTION_PROGRESS") == "1":
            correction_progress(page, info.json()["activity"]["id"])
            print("PASS verified-mode correction progress, reload, failure and exact asset selection from authenticated synthetic history")
            browser.close()
            return
        voices=[]
        page.on("response",lambda r: voices.append((r.status,r.headers.get("content-type","")))
                if r.url==PATH+"/narration" else None)
        page.get_by_role("button",name="Create and save narrated lesson").click()
        video=page.locator("video")
        expect(video).to_be_visible(timeout=75_000)
        page.wait_for_function("document.querySelector('video')?.readyState >= 2",timeout=30_000)
        assert voices==[(200,"audio/wav"),(200,"audio/wav")], voices
        watched=urljoin(BASE,video.get_attribute("src"))
        byte_read=owner.request.get(watched,headers={"Range":"bytes=0-15"})
        assert byte_read.status==206 and byte_read.headers["content-range"].startswith("bytes 0-15/")
        assert "no-store" in byte_read.headers.get("cache-control","") and not byte_read.headers.get("location")
        media=byte_read.body()
        assert media.startswith(b"\x1a\x45\xdf\xa3") or media[4:8]==b"ftyp"
        assert peer.request.get(watched,headers={"Range":"bytes=0-15"}).status==404
        assert visitor.request.get(watched,max_redirects=0).status in (401,403,302,307)

        if os.environ.get("AMARIS_E2E_WATCH") == "1":
            progress_url=watched.removesuffix("/watch")+"/progress"
            assert owner.request.get(progress_url).json()=={"prefix_ms":0,"finished":False}
            assert peer.request.get(progress_url).status==404
            expect(page.get_by_text("Your progress will be saved as you watch from the beginning.",exact=True)).to_be_visible()
            video.evaluate("async media => { media.muted = true; await media.play(); }")
            expect(page.get_by_text("Thanks for watching and learning with Amaris!",exact=True)).to_be_visible(timeout=75_000)
            assert owner.request.get(progress_url).json()["finished"]
            print("PASS real correction video saved playback and a verified end in Chromium")
        page.reload(wait_until="domcontentloaded")
        expect(page.get_by_role("button",name="Watch privately")).to_be_visible()
        page.get_by_role("button",name="Watch privately").click()
        page.wait_for_function("document.querySelector('video')?.readyState >= 2",timeout=30_000)
        assert urljoin(BASE,page.locator("video").get_attribute("src"))==watched
        quota=owner.request.get(PATH+"/generation")
        assert quota.status==200 and quota.json()["videos_remaining"]==4
        peer_list=peer.request.get(PATH+"/vault")
        assert peer_list.status==200 and peer_list.json()["items"]==[]
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        s3=boto3.client("s3",endpoint_url="http://127.0.0.1:3004",region_name="us-east-1",
                        aws_access_key_id="fixture",aws_secret_access_key="fixture",config=Config(proxies={}))
        items=s3.list_objects_v2(Bucket="classroom-fixture-only",Prefix="students/math-tutor/v1/")["Contents"]
        assert len(items)==5, len(items)
        for obj in items:
            assert "@example.test" not in obj["Key"] and auth[1]["user"]["id"] not in obj["Key"]
            head=s3.head_object(Bucket="classroom-fixture-only",Key=obj["Key"])
            assert head["ServerSideEncryption"]=="AES256"
        print("PASS live local browser, bearer validation, verified-payment gate, PostgreSQL/Redis, S3 HTTP, PDF, WAV recording, private range/playback, reload and peer/anonymous denials")
        open_history(page)
        page.get_by_text("Ask Amaris to check this mark",exact=True).click()
        page.get_by_label("What do you think was misread?").fill("Please compare the handwritten answers for numbers four and five.")
        with page.expect_response(lambda r: r.url==PATH+"/activities/review" and r.request.method=="POST") as dispute:
            page.get_by_role("button",name="Request a review").click()
        assert dispute.value.status==201, (dispute.value.status,dispute.value.text())
        expect(page.get_by_text("Mark under review",exact=True)).to_be_visible()
        expect(page.get_by_text("Requesting an Amaris review…",exact=True)).to_have_count(0)
        # Open a fresh verified browser session to prove this is stored state and not component state.
        # The local Supabase stub issues fixed JWTs but does not implement session refresh.
        audit=browser.new_context(viewport={"width":WIDTH,"height":850})
        authenticate(audit,auth[0])
        held_pdf=audit.request.get(pdf)
        assert held_pdf.status==400, (held_pdf.status,held_pdf.text()[:180])
        authenticate(peer,auth[1])
        assert peer.request.get(pdf).status==404
        audit_page=audit.new_page()
        audit_page.set_default_timeout(45_000)
        audit_page.goto(PATH,wait_until="domcontentloaded")
        open_history(audit_page)
        expect(audit_page.get_by_text("Mark under review",exact=True)).to_be_visible()
        if PROGRESS:
            summary = audit_page.get_by_role("region", name="Your topic progress")
            expect(summary.get_by_text("No scored activities to show yet.", exact=True)).to_be_visible()
            expect(summary.get_by_text("Latest score: 3/5", exact=True)).to_have_count(0)
            assert audit_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            print("PASS topic progress appears after marking; never shared to peer and removed while on review")
        assert audit_page.get_by_role("button",name="Review corrections").count()==0
        print("PASS review hold visible in a fresh authenticated visit; original PDF access blocked")
        if RELEASE:
            release_extra(audit_page, audit, peer, visitor)
        browser.close()

if __name__=="__main__":
    main()
