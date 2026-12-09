"""Actual tutor browser submissions through the frontend and isolated Django app."""
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from qa_tutor_mobile_pair import sign_in

FRONT = "http://localhost:3101"
ADMIN = "http://localhost:8100"
FILE_BYTES = b"Amaris QA worksheet. Solve 2x + 2 = 8.\n"


def dashboard(page):
    page.goto(FRONT+"/tutor/dashboard",wait_until="domcontentloaded")
    expect(page.get_by_role("heading",name="Your teaching slots",exact=True)).to_be_visible(timeout=30000)


def dashboard_submit(page, button, notice):
    button.click()
    expect(page.get_by_text(notice,exact=True)).to_be_visible(timeout=20000)


def study(page):
    dashboard(page)
    area=page.locator("section[aria-labelledby=new-tutor-slot]")
    area.locator('[name="level"]').select_option("Grade 12")
    area.locator('[name="starts_at"]').fill(DATA["start"])
    area.locator('[name="duration_hours"]').fill("2")
    area.locator('[name="zoom_join_url"]').fill("https://us02web.zoom.us/j/90000000001")
    dashboard_submit(page,area.get_by_role("button",name="Publish tutor availability"),"Your tutor availability has been published.")
    edit=page.get_by_text("Edit session details",exact=True)
    expect(edit).to_have_count(1)
    edit.click()
    page.locator('details[open] [name="duration_hours"]').fill("3")
    dashboard_submit(page,page.get_by_role("button",name="Save changes",exact=True),"Your session has been updated.")
    dashboard_submit(page,page.get_by_role("button",name="Pause this unbooked slot"),"Your availability has been paused.")
    page.get_by_text("Record attendance, assessment and homework",exact=True).click()
    page.locator('[name="attendance"]').select_option("attended")
    page.locator('[name="score"]').fill("86")
    page.locator('[name="homework"]').select_option("submitted")
    dashboard_submit(page,page.get_by_role("button",name="Save academic results"),"Academic results saved.")
    page.get_by_role("button",name="Performance",exact=True).click()
    area=page.get_by_role("region",name="Student performance",exact=True)
    expect(area.get_by_text("86%",exact=True).first).to_be_visible()
    sample=page.get_by_role("link",name=re.compile("join.*zoom|open.*zoom",re.I))
    if sample.count():
        assert "zoom.us/" in sample.first.get_attribute("href")
    expect(page.get_by_role("heading",name="Lesson videos",exact=True)).to_be_visible()
    print("PASS: published, edited and paused an availability slot; recorded marks, attendance and homework; read back performance analytics.",flush=True)


def library(page, anon):
    page.goto(FRONT+"/tutor/dashboard/library",wait_until="domcontentloaded")
    page.get_by_text("Upload a document for students",exact=True).click()
    form=page.locator("form").filter(has=page.locator('[name="sharing_permitted"]'))
    form.locator('[name="title"]').fill("QA algebra worksheet")
    form.locator('[name="resource_type"]').select_option("worksheet")
    form.locator('[name="subject"]').fill("Mathematics")
    form.locator('[name="level"]').fill("Grade 12")
    form.locator('[name="file"]').set_input_files({"name":"qa-algebra.txt","mimeType":"text/plain","buffer":FILE_BYTES})
    form.locator('[name="sharing_permitted"]').check()
    form.get_by_role("button",name="Upload to Library").click()
    expect(page.get_by_role("heading",name="QA algebra worksheet",exact=True)).to_be_visible(timeout=25000)
    page.get_by_role("searchbox",name="Search Library").fill("QA algebra worksheet")
    page.get_by_role("searchbox",name="Search Library").press("Enter")
    expect(page.get_by_role("heading",name="QA algebra worksheet",exact=True)).to_be_visible()
    link=page.get_by_role("link",name=re.compile("Download.*QA algebra worksheet",re.I))
    href=link.get_attribute("href")
    with page.expect_download(timeout=15000) as opened:
        link.click()
    assert opened.value.path().read_bytes()==FILE_BYTES
    page.get_by_role("button",name="Hide from students",exact=True).click()
    expect(page.get_by_role("button",name="Publish for students",exact=True)).to_be_visible(timeout=20000)
    assert anon.request.get(FRONT+href,max_redirects=0).status in {302,303,307,308,401,403,404}
    print("PASS: Library upload, search, exact-byte private download, publication toggle, anonymous denial.",flush=True)


def signature(form):
    form.locator('[name="signed_name"]').fill("Synthetic Tutor")
    form.locator('[name="consent"]').check()
    form.get_by_role("button",name="Submit confirmed form").click()


def personnel(page, anon):
    page.goto(FRONT+"/tutor/dashboard/personnel",wait_until="domcontentloaded")
    expect(page.get_by_text(DATA["reference"],exact=True)).to_be_visible()
    contract=page.locator("form:has(input[name=kind][value=contract])")
    signature(contract)
    expect(page.get_by_text("Form saved. Archive and administrator email are processed separately.",exact=True)).to_be_visible(timeout=25000)
    for kind in ("leave","resignation"):
        page.goto(FRONT+"/tutor/dashboard/personnel",wait_until="domcontentloaded")
        form=page.locator(f"form:has(input[name=kind][value={kind}])")
        form.locator('[name="start_date"]').fill(DATA["leave"])
        if kind=="leave":
            form.locator('[name="end_date"]').fill(DATA["return"])
        form.locator('[name="body"]').fill("Synthetic isolated request: no actual personnel action.")
        signature(form)
        expect(page.get_by_text("Form saved. Archive and administrator email are processed separately.",exact=True)).to_be_visible(timeout=25000)
    pdfs=page.get_by_role("link",name="Download your PDF",exact=True)
    expect(pdfs).to_have_count(3)
    for i in range(3):
        link=pdfs.nth(i)
        href=link.get_attribute("href")
        with page.expect_download(timeout=15000) as opened:
            link.click()
        assert opened.value.path().read_bytes().startswith(b"%PDF-")
        assert anon.request.get(FRONT+href,max_redirects=0).status in {302,303,307,308,401,403,404}
    print("PASS: accepted the synthetic agreement; filed leave and resignation; downloaded three private PDFs; anonymous denial.",flush=True)


def earnings(page, admin):
    dashboard(page)
    page.get_by_role("button",name="Earnings",exact=True).click()
    expect(page.get_by_text("No confirmed bank payments yet.",exact=True)).to_be_visible()
    path=f"/admin/content/tutorpayout/{DATA['payout']}/record-eft/"
    admin.goto(ADMIN+"/admin/login/?next="+path,wait_until="domcontentloaded")
    admin.locator('[name="username"]').fill("qa-eft-owner")
    admin.locator('[name="password"]').fill(os.environ["QA_ADMIN_PASSWORD"])
    admin.get_by_role("button",name="Log in",exact=True).click()
    admin.wait_for_url(re.compile("/record-eft/$"),timeout=20000)
    for k,v in {"reference":"BANK-EFT-12345","amount":"150.00","last_four":"1234","confirmed_at":DATA["settled_at"]}.items():
        admin.locator(f'[name="{k}"]').fill(v)
    admin.locator('[name="bank_verified"]').check()
    admin.locator('[name="live_sale_verified"]').check()
    with admin.expect_response(lambda res: res.request.method=="POST" and urlsplit(res.url).path==path,timeout=20000) as submitted:
        admin.locator('form:has([name=reference])').locator('[type=submit]').click()
    status=submitted.value.status
    print(f"EFT admin POST HTTP {status}",flush=True)
    if status not in {302,303}:
        admin.wait_for_load_state("domcontentloaded")
        errors=admin.locator(".errorlist li").all_inner_texts()
        for error in errors:
            print("EFT synthetic validation: "+error[:160],flush=True)
        raise AssertionError("Admin did not record the synthetic EFT.")
    admin.wait_for_url(re.compile("/tutorpayout/\\d+/change/$"),timeout=20000)
    expect(admin.get_by_text(re.compile("Settled EFT recorded"))).to_be_visible(timeout=12000)
    dashboard(page)
    page.get_by_role("button",name="Earnings",exact=True).click()
    row=page.get_by_text("BANK-EFT-12345",exact=True)
    expect(row).to_be_visible()
    expect(page.get_by_text("1000001234",exact=True)).to_have_count(0)
    print("PASS: unpaid history was empty; actual Django superuser form recorded a synthetic EFT and the private Dashboard displayed it.",flush=True)


DATA=json.loads(Path(os.environ["QA_DATA_FILE"]).read_text())
with sync_playwright() as p:
    browser=p.chromium.launch()
    ctx=browser.new_context(viewport={"width":390,"height":844},timezone_id="Africa/Johannesburg",accept_downloads=True)
    anon=browser.new_context()
    failures=[]
    try:
        sign_in(ctx,FRONT)
    except Exception as error:
        print(f"BLOCK: tutor browser sign-in ({type(error).__name__})",flush=True)
        raise SystemExit(1) from None
    for name, action in [("teaching-performance", lambda: study(ctx.new_page())),
                         ("library", lambda: library(ctx.new_page(),anon)),
                         ("personnel", lambda: personnel(ctx.new_page(),anon)),
                         ("earnings", lambda: earnings(ctx.new_page(),browser.new_page()))]:
        print("START "+name,flush=True)
        try:
            action()
        except Exception as error:
            failures.append(name)
            # Only fixture-safe locators, never a call log or browser content.
            line=getattr(error,"__traceback__",None)
            stack_line=0
            while line:
                if line.tb_frame.f_code.co_filename.endswith("qa-tutor-dashboard-e2e.py"):
                    stack_line=line.tb_lineno
                line=line.tb_next
            print(f"BLOCK {name}: {type(error).__name__} at test line {stack_line}",flush=True)
    browser.close()
    assert not failures, ", ".join(failures)
