"""Cold signed-in staging route audit. Reads only; never submits a form."""
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

ROUTES = {
    "/tutor/dashboard": ("dashboard", "Your teaching slots"),
    "/tutor/dashboard/library": ("library", "Library"),
    "/tutor/dashboard/personnel": ("personnel", "Employment and personnel forms"),
}
INIT = """() => {
  window.__tutorQA = {lcp: 0, cls: 0};
  let last = -9999, first = -9999, session = 0;
  new PerformanceObserver(list => {
    for (const entry of list.getEntries()) window.__tutorQA.lcp = entry.startTime;
  }).observe({type:'largest-contentful-paint', buffered:true});
  new PerformanceObserver(list => {
    for (const entry of list.getEntries()) {
      if (entry.hadRecentInput) continue;
      if (entry.startTime-last >= 1000 || entry.startTime-first >= 5000) {
        first = entry.startTime; session = 0;
      }
      session += entry.value; last = entry.startTime;
      window.__tutorQA.cls = Math.max(session, window.__tutorQA.cls);
    }
  }).observe({type:'layout-shift', buffered:true});
}"""


def p75(values):
    return sorted(values)[math.ceil(0.75 * len(values)) - 1]


def clean_layout(page, label):
    assert page.locator("h1").count() == 1, f"{label}: expected one main heading"
    dims = page.evaluate("() => [innerWidth, Math.max(document.body.scrollWidth, document.documentElement.scrollWidth)]")
    assert dims[1] <= dims[0] + 2, f"{label}: horizontal overflow {dims[1] - dims[0]}px"
    for text in ("Tutor service unavailable", "Tutor access requires approval", "The Library is temporarily unavailable.",
                 "Personnel forms unavailable or tutor approval required."):
        assert page.get_by_text(text, exact=True).count() == 0, f"{label}: unavailable content"


def audit(browser, authenticated, origin, existing_page):
    assert set(json.loads(Path(os.environ["QA_TUTOR_ROUTES"]).read_text())) == set(ROUTES), (
        "Tutor route inventory changed. Add every new route to the audit before passing it."
    )
    axe = Path(os.environ["QA_AXE_JS"]).read_text()
    summaries, findings, resources, failures = [], set(), set(), set()
    for profile, width, height in (("mobile-4g", 390, 844), ("desktop", 1440, 900)):
        ctx = browser.new_context(storage_state=authenticated.storage_state(), viewport={"width":width,"height":height},
                                  device_scale_factor=2 if width==390 else 1, is_mobile=width==390, has_touch=width==390,
                                  timezone_id="Africa/Johannesburg", reduced_motion="reduce")
        ctx.add_init_script("(" + INIT + ")()")
        for path, (name, heading) in ROUTES.items():
            all_samples = []
            for i in range(4):
                page = ctx.new_page()
                page.set_default_timeout(15000)
                cdp = ctx.new_cdp_session(page)
                cdp.send("Network.enable")
                cdp.send("Network.setCacheDisabled", {"cacheDisabled":True})
                if width == 390:
                    cdp.send("Network.emulateNetworkConditions", {"offline":False,"latency":80,
                             "downloadThroughput":200000,"uploadThroughput":93750})
                    cdp.send("Emulation.setCPUThrottlingRate", {"rate":2})

                def response(result):
                    u = urlsplit(result.url)
                    if u.netloc != urlsplit(origin).netloc:
                        return
                    if result.status >= 400 and result.request.resource_type in {"script","stylesheet","image","font","document","fetch","xhr"}:
                        resources.add((name, result.request.resource_type, result.status))

                page.on("response", response)
                page.on("pageerror", lambda _: failures.add((profile,name,"uncaught-browser-error")))
                res = page.goto(origin + path, wait_until="domcontentloaded")
                assert res and res.status == 200, f"{name}: document was not HTTP 200"
                page.get_by_role("heading", name=heading, exact=True).wait_for()
                if name == "dashboard":
                    page.get_by_role("heading", name="Lesson videos", exact=True).wait_for()
                page.wait_for_timeout(950)
                assert urlsplit(page.url).path == path, f"{name}: unexpected redirect"
                clean_layout(page, name + " " + profile)
                metrics = page.evaluate("""() => {
                  const nav = performance.getEntriesByType('navigation')[0];
                  return {ttfb: Math.round(nav.responseStart), lcp: Math.round(window.__tutorQA.lcp || 0),
                          cls: +window.__tutorQA.cls.toFixed(3)};
                }""")
                assert metrics["lcp"] > 0, f"{name}: no LCP sample"
                all_samples.append(metrics)
                if i == 0:
                    page.evaluate("() => {" + axe + "\n}")
                    violations = page.evaluate("""async () => {
                      const result = await window.axe.run(document, {runOnly: {type: 'tag',
                          values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}});
                      return result.violations.map(v => ({id:v.id, impact:v.impact, nodes:v.nodes.map(n =>
                        ({selector:n.target.map(t=>String(t).split('#')[0]).join(' ').slice(0,85)}))
                      }));
                    }""")
                    for violation in violations:
                        findings.add((name, profile, violation["id"], violation["impact"], len(violation["nodes"])))
                page.close()
            summary = {"page":name,"profile":profile,"samples":len(all_samples),
                       **{key:p75([x[key] for x in all_samples]) for key in ("ttfb","lcp","cls")}}
            summaries.append(summary)
            print("TUTOR_METRIC "+json.dumps(summary,sort_keys=True),flush=True)
        ctx.close()

    existing_page.set_viewport_size({"width":320,"height":860})
    # Navigate via the visible links; use keyboard for the reverse trip.
    for item, heading in (("Library","Library"),("Employment and personnel forms","Employment and personnel forms")):
        existing_page.goto(origin + "/tutor/dashboard", wait_until="domcontentloaded")
        link = existing_page.get_by_role("link",name=re.compile("^"+item))
        link.focus()
        existing_page.keyboard.press("Enter")
        existing_page.get_by_role("heading", name=heading, exact=True).wait_for()
        existing_page.wait_for_timeout(300)
        clean_layout(existing_page, item+" at 320px")
        back = existing_page.get_by_role("link",name=re.compile("tutor dashboard",re.I))
        back.focus()
        existing_page.keyboard.press("Enter")
        existing_page.get_by_role("heading",name="Your teaching slots",exact=True).wait_for()
    print("TUTOR_LAYOUT passed keyboard drilldown and return links at 320px.",flush=True)
    for item in sorted(findings):
        print("TUTOR_AXE " + json.dumps(item),flush=True)
    for item in sorted(resources | failures, key=str):
        print("TUTOR_BROWSER_FINDING " + json.dumps(item),flush=True)
    for row in summaries:
        if row["lcp"] > 2500 or row["cls"] > 0.1:
            print(f"TUTOR_BUDGET {row['page']} {row['profile']} outside lab target",flush=True)
    print("TUTOR_SUMMARY " + json.dumps({"profiles":len(summaries),"accessibility":len(findings),
          "resources":len(resources),"exceptions":len(failures)},sort_keys=True),flush=True)
