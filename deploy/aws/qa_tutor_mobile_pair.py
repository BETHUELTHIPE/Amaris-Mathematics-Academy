"""Compare immutable tutor frontend images against the same AWS staging APIs."""
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from qa_tutor_surfaces import INIT, ROUTES, clean_layout, p75


def sign_in(ctx, origin):
    page=ctx.new_page()
    page.set_default_timeout(40000)
    assert page.goto(origin+"/tutor/login",wait_until="domcontentloaded").status==200
    page.locator('input[name="email"]').fill(os.environ["STAGING_TEST_TUTOR_EMAIL"])
    page.locator('input[name="password"]').fill(os.environ["STAGING_TEST_TUTOR_PASSWORD"])
    page.get_by_role("button",name="Sign in to tutor dashboard").click()
    page.wait_for_function("() => location.pathname==='/tutor/dashboard' || location.search.includes('error=')",timeout=35000)
    assert urlsplit(page.url).path=="/tutor/dashboard", "Staging tutor sign-in rejected."
    page.get_by_role("heading",name="Your teaching slots",exact=True).wait_for()
    page.close()


def sample(ctx, origin, path, name, heading):
    page=ctx.new_page()
    page.set_default_timeout(30000)
    cdp=ctx.new_cdp_session(page)
    cdp.send("Network.enable")
    cdp.send("Network.setCacheDisabled", {"cacheDisabled":True})
    cdp.send("Network.emulateNetworkConditions", {"offline":False,"latency":80,
             "downloadThroughput":200000,"uploadThroughput":93750})
    cdp.send("Emulation.setCPUThrottlingRate", {"rate":2})
    failures=[]
    page.on("pageerror", lambda _: failures.append("uncaught-browser-error"))
    response=page.goto(origin+path,wait_until="domcontentloaded")
    assert response and response.status==200 and urlsplit(page.url).path==path, "This route did not open without redirect."
    page.get_by_role("heading",name=heading,exact=True).wait_for()
    if name=="dashboard":
        page.get_by_role("heading",name="Lesson videos",exact=True).wait_for()
    page.wait_for_timeout(950)
    clean_layout(page,name)
    assert not failures, "An uncaught browser exception occurred."
    metrics=page.evaluate("""() => {
      const nav=performance.getEntriesByType('navigation')[0];
      return {lcp:Math.round(window.__tutorQA.lcp||0), cls:+window.__tutorQA.cls.toFixed(3),
              ttfb:Math.round(nav.responseStart)};
    }""")
    assert metrics["lcp"]>0, "No Largest Contentful Paint sample."
    page.close()
    return metrics


def main():
    reports={}
    with sync_playwright() as p:
        browser=p.chromium.launch()
        cases={}
        for label, port in [("baseline",3101),("candidate",3102)]:
            origin=f"http://localhost:{port}"
            ctx=browser.new_context(viewport={"width":390,"height":844},device_scale_factor=2,is_mobile=True,
                                    has_touch=True,timezone_id="Africa/Johannesburg",reduced_motion="reduce")
            ctx.add_init_script("("+INIT+")()")
            print(f"PAIR {label}: signing in with the approved AWS staging fixture.",flush=True)
            sign_in(ctx,origin)
            cases[label]=(ctx,origin)
        for path,(name,heading) in ROUTES.items():
            samples={label:[] for label in cases}
            for i in range(4):
                order=list(cases) if i%2==0 else list(reversed(cases))
                for label in order:
                    ctx,origin=cases[label]
                    try:
                        value=sample(ctx,origin,path,name,heading)
                    except Exception as exc:
                        print(f"BLOCK: {label} {name} mobile sample {i+1}: {type(exc).__name__}",flush=True)
                        raise SystemExit(1) from None
                    samples[label].append(value)
            reports[name]={tag:{"samples":len(rows), **{k:p75([row[k] for row in rows]) for k in ("lcp","ttfb","cls")}}
                           for tag,rows in samples.items()}
            print("PAIR_METRIC "+json.dumps({"page":name,**reports[name]},sort_keys=True),flush=True)
        ctx,origin=cases["candidate"]
        page=ctx.new_page()
        page.goto(origin+"/tutor/dashboard",wait_until="domcontentloaded")
        axe=Path(os.environ["QA_AXE_JS"]).read_text()
        page.evaluate("() => {"+axe+"\n}")
        nav=page.get_by_role("navigation",name="Tutor workspace",exact=True)
        assert nav.get_by_role("link").count()==3, "Candidate workspace navigation did not render."
        chart=page.locator("[aria-hidden=true]").filter(has=page.locator(".recharts-surface"))
        first=page.get_by_role("heading",name="Sessions per week",exact=True)
        if first.count():
            first.scroll_into_view_if_needed()
            page.locator(".recharts-surface").first.wait_for(timeout=30000)
        violations=page.evaluate("""async () => (await window.axe.run(document, {runOnly:
             {type:'rule',values:['aria-hidden-focus']}})).violations.map(rule=>rule.id)""")
        print("PAIR_ACCESSIBILITY "+json.dumps(violations),flush=True)
        assert not violations, "Candidate still has chart focus accessibility violations."
        for ctx,_ in cases.values():
            ctx.close()
        browser.close()
    print("PAIR_COMPLETE "+json.dumps(reports,sort_keys=True),flush=True)


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print(f"BLOCK: paired staging comparison failed ({type(exc).__name__}); no credentials logged.",flush=True)
        raise SystemExit(1) from None
