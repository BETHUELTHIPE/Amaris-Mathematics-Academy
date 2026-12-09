"""Signed-in student browser workflows against the real release builds and disposable records."""
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
from playwright.sync_api import TimeoutError, expect, sync_playwright

SITE="http://localhost:3101"
ROUTES=("/dashboard","/dashboard/orders","/dashboard/notifications","/dashboard/library")
DATA=json.loads(Path(os.environ["QA_DATA_FILE"]).read_text())
FILE_BYTES=b"Amaris synthetic Library worksheet.\n"
HOMEWORK=b"Amaris synthetic student homework.\n"


def go(page,path):
    page.goto(SITE+path,wait_until="domcontentloaded")


def login(ctx,prefix):
    page=ctx.new_page()
    go(page,"/login?next=%2Fdashboard")
    form=page.locator('form:has(input[name="password"])')
    form.locator('input[name="email"]').fill(os.environ[f"{prefix}_QA_EMAIL"])
    form.locator('input[name="password"]').fill(os.environ[f"{prefix}_QA_PASSWORD"])
    form.get_by_role("button",name="Log in securely").click()
    page.wait_for_url(SITE+"/dashboard",timeout=35000)
    expect(page.get_by_role("navigation",name="Dashboard navigation")).to_be_visible(timeout=20000)
    page.close()


def verify_route_inventory():
    assert set(json.loads(Path(os.environ["QA_STUDENT_ROUTES"]).read_text()))==set(ROUTES)


def overview(page):
    go(page,"/dashboard")
    shelf=page.locator("#my-courses")
    expect(shelf.get_by_role("heading",name=DATA["course"],exact=True)).to_be_visible()
    link=shelf.get_by_role("link",name=re.compile(DATA["course"]))
    href=link.get_attribute("href")
    assert href.startswith("/learn/")
    link.click()
    expect(page.get_by_role("heading",name=DATA["lesson"],exact=True)).to_be_visible()
    page.get_by_role("button",name="Save progress",exact=True).click()
    page.wait_for_url(re.compile(r"/dashboard\?progress_saved=1"))
    expect(page.locator("#my-courses").get_by_text(re.compile("Resume:.*1% complete"))).to_be_visible()
    page.reload(wait_until="domcontentloaded")
    expect(page.locator("#my-courses").get_by_text(re.compile("Resume:.*1% complete"))).to_be_visible()
    page.locator("#requested-videos").get_by_role("link",name=re.compile(DATA["video_topic"])).click()
    expect(page.get_by_text("Paid and queued",exact=True).first).to_be_visible()
    assert page.locator("video").count()==0
    print("PASS: Overview showed the paid course, saved lesson progress across reload, and opened the paid video request without exposing a video before fulfilment.",flush=True)
    return href


def orders(page, anon, other):
    go(page,"/dashboard/orders")
    paths=[]
    click_failures=[]
    for title in (DATA["course"],DATA["topic"],DATA["video_topic"]):
        card=page.locator("article").filter(has=page.get_by_role("heading",name=title,exact=True))
        expect(card.get_by_role("link",name="View details")).to_be_visible()
        invoice=card.get_by_role("link",name="Download invoice",exact=True)
        addr=invoice.get_attribute("href")
        direct=page.request.get(SITE+addr,max_redirects=0)
        pdf=direct.ok and direct.body().startswith(b"%PDF-")
        print(f"Invoice endpoint {urlsplit(addr).path}: HTTP {direct.status}, PDF={pdf}",flush=True)
        if not pdf:
            click_failures.append(urlsplit(addr).path+" endpoint failed")
            continue
        try:
            with page.expect_download(timeout=6500) as response:
                invoice.click()
            assert response.value.path().read_bytes().startswith(b"%PDF-")
        except (AssertionError, TimeoutError):
            click_failures.append(urlsplit(addr).path+" UI click did not download")
        paths.append(addr)
    for addr in paths:
        anonymous=anon.request.get(SITE+addr,max_redirects=0)
        foreign=other.request.get(SITE+addr,max_redirects=0)
        assert anonymous.status in {302,303,307,308,401,403,404}
        assert foreign.status in {401,403,404}
    booking=page.locator("article").filter(has=page.get_by_role("heading",name=DATA["topic"],exact=True))
    booking.get_by_role("link",name="View details").click()
    expect(page.get_by_role("heading",name="Your homework",exact=True)).to_be_visible()
    page.locator('input[name="file"]').set_input_files({"name":"qa-homework.txt","mimeType":"text/plain","buffer":HOMEWORK})
    page.get_by_role("button",name="Submit homework privately",exact=True).click()
    expect(page.get_by_text("Submitted: qa-homework.txt",exact=True)).to_be_visible(timeout=25000)
    page.reload(wait_until="domcontentloaded")
    expect(page.get_by_text("Submitted: qa-homework.txt",exact=True)).to_be_visible()
    print("PASS: Orders showed course, class and video purchases; homework persisted.",flush=True)
    for problem in click_failures:
        print("INVOICE FINDING: "+problem,flush=True)
    assert not click_failures, "Invoice click or endpoint checks failed."
    print("PASS: all three invoice buttons downloaded private PDFs and denied wrong users.",flush=True)


def notifications(page):
    go(page,"/dashboard/notifications")
    for heading in ("Payment confirmation","Live class confirmed","Live class reminder","Video request queued"):
        expect(page.get_by_role("heading",name=heading,exact=True).first).to_be_visible()
    alert=page.locator("article").filter(has=page.get_by_role("heading",name="Video request queued",exact=True))
    alert.get_by_role("link",name="View update",exact=True).click()
    expect(page.get_by_text("Paid and queued",exact=True).first).to_be_visible()
    print("PASS: Notifications showed owner-only transaction events and the video notification opened the correct order.",flush=True)


def library(page, anon):
    go(page,"/dashboard/library")
    page.get_by_role("searchbox",name="Search Library").fill("QA integration worksheet")
    page.get_by_role("searchbox",name="Search Library").press("Enter")
    expect(page.get_by_role("heading",name="QA integration worksheet",exact=True)).to_be_visible()
    expect(page.get_by_text("QA unpublished worksheet",exact=True)).to_have_count(0)
    link=page.get_by_role("link",name=re.compile("Download.*QA integration worksheet",re.I))
    href=link.get_attribute("href")
    with page.expect_download(timeout=18000) as response:
        link.click()
    assert response.value.path().read_bytes()==FILE_BYTES
    assert anon.request.get(SITE+href,max_redirects=0).status in {302,303,307,308,401,403,404}
    assert page.request.get(SITE+f"/api/library/{DATA['hidden']}/download?role=student",max_redirects=0).status in {403,404}
    print("PASS: Library searched and downloaded the correct worksheet; direct access to unpublished or anonymous files was denied.",flush=True)


def security(ctx, other, lesson_path):
    # A different real student must see neither the owner's purchases nor notification events.
    page=other.new_page()
    go(page,"/dashboard/orders")
    expect(page.get_by_role("heading",name=DATA["other_topic"],exact=True)).to_be_visible()
    for heading in (DATA["course"],DATA["topic"],DATA["video_topic"]):
        expect(page.get_by_role("heading",name=heading,exact=True)).to_have_count(0)
    go(page,"/dashboard/notifications")
    expect(page.get_by_role("heading",name="Video request queued",exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile(re.escape(DATA["other_topic"])))).to_be_visible()
    expect(page.get_by_role("heading",name="Payment confirmation",exact=True)).to_have_count(0)
    expect(page.get_by_role("heading",name="Live class confirmed",exact=True)).to_have_count(0)
    expect(page.get_by_text(re.compile(re.escape(DATA["video_topic"])))).to_have_count(0)
    go(page,lesson_path)
    expect(page.get_by_role("heading",name=DATA["lesson"],exact=True)).to_have_count(0)
    assert "Differentiate x²." not in page.locator("main").inner_text()
    page.close()
    own=ctx.new_page()
    own.set_viewport_size({"width":1440,"height":900})
    go(own,"/dashboard")
    own.get_by_role("navigation",name="Dashboard navigation").get_by_role("link",name="Profile & security").click()
    own.wait_for_url(re.compile("/forgot-password"))
    expect(own.get_by_role("button",name="Update password")).to_have_count(0)
    go(own,"/dashboard")
    signout=own.get_by_role("button",name=re.compile("sign out",re.I))
    if not signout.count():
        menu=own.get_by_role("button",name=re.compile("account",re.I))
        if menu.count():
            menu.first.click()
    expect(signout.first).to_be_visible()
    signout.first.click()
    own.wait_for_url(re.compile("/login"),timeout=20000)
    go(own,"/dashboard/orders")
    own.wait_for_url(re.compile("/login"),timeout=20000)
    print("PASS: second student saw no owner data; ordinary session could not reset the password; signing out reprotected orders.",flush=True)


def main():
    verify_route_inventory()
    with sync_playwright() as p:
        browser=p.chromium.launch()
        ctx=browser.new_context(viewport={"width":390,"height":844},timezone_id="Africa/Johannesburg",accept_downloads=True)
        other=browser.new_context()
        anon=browser.new_context()
        for path in ROUTES:
            page=anon.new_page()
            go(page,path)
            page.wait_for_url(re.compile("/login"),timeout=20000)
            page.close()
        print("PASS: anonymous navigation denied on all four dashboard pages.",flush=True)
        login(ctx,"OWNER")
        login(other,"OTHER")
        result={}
        failures=[]
        action_list=[
            ("overview",lambda: result.update(lesson=overview(ctx.new_page()))),
            ("orders",lambda: orders(ctx.new_page(),anon,other)),
            ("notifications",lambda: notifications(ctx.new_page())),
            ("library",lambda: library(ctx.new_page(),anon)),
            ("authorization",lambda: security(ctx,other,result.get("lesson",f"/learn/{DATA['course_slug']}/qa-differentiation"))),
        ]
        for label,fn in action_list:
            try:
                fn()
            except Exception as exc:
                failures.append(label)
                tb=exc.__traceback__
                line=0
                while tb:
                    if tb.tb_frame.f_code.co_filename.endswith("qa-student-dashboard-e2e.py"):
                        line=tb.tb_lineno
                    tb=tb.tb_next
                print(f"BLOCK: {label} ({type(exc).__name__}, test line {line}). No credentials or private contents logged.",flush=True)
        browser.close()
        assert not failures, ", ".join(failures)


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print(f"Student dashboard audit did not fully pass: {type(exc).__name__}",flush=True)
        raise SystemExit(1) from None
