"""TEMPORARY: look at the public staging pages as a visitor. Reads only; signs in to nothing and submits nothing."""
import asyncio
import os
from playwright.async_api import async_playwright

SITE = os.environ.get("SITE", "https://16.171.164.5")
PAGES = ["/", "/courses", "/pricing", "/about", "/contact", "/how-it-works", "/book-online-live-class", "/request-a-video",
         "/matric-upgrades", "/ai-software-developer", "/support-our-project", "/ai-guide", "/tutor/apply", "/login", "/register"]
LOOK = """() => ({h1: document.querySelectorAll('h1').length, wide: document.documentElement.scrollWidth - innerWidth,
    font: [...document.fonts].some(f => /Red Hat/.test(f.family) && f.status === 'loaded'),
    moves: document.getAnimations().length, script: !!document.querySelector('script[src*="motion.js"]')})"""
VIEWS = {"phone": dict(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True), "computer": dict(viewport={"width": 1440, "height": 900})}
bad = []


async def tour(browser, size, motion):
    context = await browser.new_context(ignore_https_errors=True, reduced_motion=motion, **VIEWS[size])
    page = await context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)[:120]))
    page.on("response", lambda r: errors.append(f"{r.status} {r.url.split('/', 3)[-1][:80]}") if r.status >= 400 and r.url.startswith(SITE) else None)
    for path in PAGES:
        errors.clear()
        reply = await page.goto(SITE + path, wait_until="load", timeout=45000)
        await page.wait_for_timeout(1500)
        seen = await page.evaluate(LOOK)
        good = reply.status == 200 and seen["h1"] >= 1 and seen["wide"] <= 0 and seen["font"] and seen["script"] and not errors
        print("PAGE", "OK " if good else "BAD", size, motion, path, reply.status, seen, errors[:3], flush=True)
        if not good:
            bad.append((size, motion, path))
        if motion == "reduce" and path in ("/", "/courses", "/pricing", "/login"):
            await page.screenshot(path=f"/tmp/shots/{size}-{path.strip('/') or 'home'}.png", full_page=True)
    await context.close()


async def main():
    os.makedirs("/tmp/shots", exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.environ.get("CHROME") or None)
        await asyncio.gather(*(tour(browser, s, m) for s in VIEWS for m in ("no-preference", "reduce")))
        await browser.close()
    print("BAD", bad)
    assert not bad
    print("NEW_DESIGN_OK")

asyncio.run(main())
