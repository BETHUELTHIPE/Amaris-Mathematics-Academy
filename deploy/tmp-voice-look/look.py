import json, urllib.request
from playwright.sync_api import expect, sync_playwright
O="https://16.171.164.5"
for path in ("/", "/ai-guide", "/ai-guide/welcome.mp3", "/courses", "/login", "/register", "/contact", "/admin/login/", "/health/ready/"):
    with urllib.request.urlopen(O+path, timeout=15) as r:
        print("PAGE", path, r.status, r.headers["Content-Type"], "| mic:", r.headers.get("Permissions-Policy"), "| csp:", (r.headers.get("Content-Security-Policy") or "")[:160])
with sync_playwright() as pw:
    b=pw.chromium.launch(args=["--autoplay-policy=user-gesture-required"])
    p=b.new_page(viewport={"width":390,"height":844}); errs=[]; p.on("pageerror",lambda e:errs.append(str(e)))
    p.goto(O+"/ai-guide"); p.wait_for_load_state("networkidle")
    st=p.get_by_text("Select Listen to hear this explanation.")
    expect(p.get_by_label("Speaking voice")).to_have_value("amaris"); expect(st).to_be_visible()
    for i in range(10):
        p.get_by_role("button",name="Listen",exact=True).click()
        expect(p.get_by_text("Finished reading.",exact=False)).to_be_visible(timeout=25000)
        print("LISTEN step",i+1,"played to the end",flush=True)
        if i<9: p.get_by_role("button",name="Next step").click()
    print("MIC allowed:",p.evaluate("document.featurePolicy ? document.featurePolicy.allowsFeature('microphone') : 'unknown'"),"ERRORS",errs)
