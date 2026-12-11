"""Test the visible student panel with synthetic guarded API responses, not a mail service."""
from playwright.sync_api import expect, sync_playwright


BASE = "http://127.0.0.1:3000/dashboard/ai-math-tutor"
PATH = BASE + "/guardian"


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        for width in (320, 1440):
            context = browser.new_context(viewport={"width": width, "height": 870})
            page = context.new_page()
            page.set_default_timeout(30_000)
            contact = {"status": "not_set", "email": None}
            writes = []

            def guardian(route):
                method = route.request.method
                if method == "PUT":
                    assert route.request.post_data_json == {"email": "parent@example.test"}
                    writes.append(method)
                    contact.update(status="pending_review", email="parent@example.test")
                    route.fulfill(json=contact)
                elif method == "DELETE":
                    writes.append(method)
                    contact.update(status="not_set", email=None)
                    route.fulfill(status=204)
                else:
                    assert method == "GET"
                    route.fulfill(json=contact)

            page.route(PATH, guardian)
            page.goto(BASE, wait_until="domcontentloaded")
            heading = page.get_by_role("heading", name="Parent or guardian contact")
            expect(heading).to_be_visible()
            field = page.get_by_label("Parent or guardian email")
            field.fill("parent@example.test")
            page.get_by_role("button", name="Save contact").click()
            expect(page.get_by_text("Not yet verified.", exact=False)).to_be_visible()
            page.reload(wait_until="domcontentloaded")
            expect(field).to_have_value("parent@example.test")
            page.get_by_role("button", name="Remove contact").click()
            expect(page.get_by_text("Progress sharing was withdrawn.", exact=False)).to_be_visible()
            expect(field).to_have_value("")
            assert writes == ["PUT", "DELETE"]
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.unroute(PATH)
            page.route(PATH, lambda route: route.fulfill(status=404, json={"detail": "Disabled"}))
            with page.expect_response(PATH):
                page.reload(wait_until="domcontentloaded")
            expect(heading).to_have_count(0)
            context.close()

        # Reach the real gateway directly without browser route interception.
        foreign = playwright.request.new_context(extra_http_headers={"Origin": "https://foreign.example.test"})
        for response in (foreign.put(PATH, data={"email": "parent@example.test"}), foreign.delete(PATH)):
            assert response.status == 403
        # Exercise the route's guard independently of Vite's outer Origin denial.
        same_origin = playwright.request.new_context(extra_http_headers={
            "Origin": "http://127.0.0.1:3000", "Sec-Fetch-Site": "cross-site",
        })
        forbidden = same_origin.delete(PATH)
        assert forbidden.status == 403
        assert forbidden.json()["detail"] == "Cross-site requests are not allowed."
        directives = {part.strip().lower() for part in forbidden.headers.get("cache-control", "").split(",")}
        assert "no-store" in directives, forbidden.headers
        assert "public" not in directives, forbidden.headers
        anonymous = playwright.request.new_context()
        response = anonymous.get(PATH)
        assert response.status == 401
        print("Guardian panel (320 and 1440 px), save/reload/revoke and fail-closed gateway passed.")
        browser.close()


if __name__ == "__main__":
    main()
