"""Browser acceptance of dashboard exam-paper shortcuts using the synthetic student fixture."""

from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from student_dashboard_speed import ARTIFACTS, CURRENT, layout_fits, signed_context, start_fixtures

ROUTE = "/dashboard/exam-papers"
OFFICIAL = {"www.education.gov.za"}


def main():
    start_fixtures()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--no-sandbox"])
        for width, height in [(390, 844), (1440, 1000)]:
            ctx = signed_context(browser, CURRENT, width, height)
            page = ctx.new_page()
            page.goto(CURRENT + "/dashboard")
            if width == 390:
                page.get_by_role("link", name="Browse exam papers", exact=True).click()
            else:
                page.get_by_role("navigation", name="Dashboard navigation").get_by_role(
                    "link", name="Past papers & memos", exact=True
                ).click()
            page.wait_for_url("**" + ROUTE, timeout=20000)
            expect(page.get_by_role("heading", name="Past papers & memos", exact=True)).to_be_visible()
            expect(page.get_by_role("heading", name="Official exam archives")).to_be_visible()
            layout_fits(page)
            content = page.get_by_role("region", name="Official exam archives")
            for link in content.get_by_role("link").all():
                target = urlsplit(link.get_attribute("href"))
                assert target.scheme == "https" and target.hostname in OFFICIAL, target
                assert link.get_attribute("target") == "_blank"
                assert "noreferrer" in link.get_attribute("rel").split()
            questions = content.get_by_role("link", name="Open question paper", exact=False)
            memos = content.get_by_role("link", name="Open memorandum", exact=False)
            expect(questions).to_have_count(48)
            expect(memos).to_have_count(48)
            english = questions.first.get_attribute("href")
            content.get_by_label("Year").select_option("2024")
            expect(questions).to_have_count(4)
            content.get_by_label("Year").select_option("2025")
            content.get_by_label("Language").select_option("Afrikaans")
            assert questions.first.get_attribute("href") != english
            content.get_by_label("Subject").select_option("Mathematical Literacy")
            expect(content.get_by_text("Mathematical Literacy Paper 1", exact=True)).to_have_count(2)
            layout_fits(page)
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=ARTIFACTS / f"exam-papers-{width}.png")
            print(f"EXAM_LINKS_VISIBLE_AND_FIT width={width}", flush=True)
            ctx.close()
        ctx = signed_context(browser, CURRENT, 390, 844, signed=False)
        page = ctx.new_page()
        page.goto(CURRENT + ROUTE)
        page.wait_for_url("**/login?next=**", timeout=18000)
        assert parse_qs(urlsplit(page.url).query).get("next") == [ROUTE]
        expect(page.get_by_role("heading", name="Official exam archives")).to_have_count(0)
        print("SIGNED_OUT_GUARD_PASSED", flush=True)
        ctx.close()
        browser.close()


if __name__ == "__main__":
    main()
