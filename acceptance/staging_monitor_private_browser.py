"""Staging rollout gate, run with disposable Django and Airflow browser identities.

No videos, emails, workflow changes or trace payloads are sent. Never attach a
browser trace, HAR, screenshot, cookie or credentials from this check.
"""
import json
import os
import re
import time
from urllib.parse import urlsplit
from playwright.sync_api import expect, sync_playwright
from types import SimpleNamespace

BASE=os.environ["AMARIS_MONITOR_STAGING_BASE"].rstrip("/")
allowed={"16.171.164.5","51.20.206.175"}
parsed=urlsplit(BASE)
assert parsed.scheme=="https" and parsed.hostname in allowed and parsed.path=="" and not parsed.username
assert os.environ.get("AMARIS_MONITOR_EXPECTED_TASK_REVISION"), "Identify the candidate task revision before running acceptance"
secrets={k:os.environ[k] for k in ("AMARIS_MONITOR_ADMIN_USER","AMARIS_MONITOR_ADMIN_PASSWORD","AMARIS_MONITOR_STAFF_USER",
    "AMARIS_MONITOR_STAFF_PASSWORD","AMARIS_MONITOR_AIRFLOW_VIEWER_USER","AMARIS_MONITOR_AIRFLOW_VIEWER_PASSWORD")}
ROOT="/admin/monitoring/"
PATHS={"Grafana":"grafana/","Prometheus":"prometheus/","Flower":"flower/","Airflow charts":"airflow-runs/",
       "Student workflows":"student-workflows/","Tutor workflows":"tutor-workflows/","Video requests":"video-requests/"}


def api(page,path):
    found=page.evaluate("""async (path) => {
      const r = await fetch(path, {credentials:'same-origin',cache:'no-store',redirect:'manual'});
      return {status:r.status, data:await r.json().catch(()=>null)};
    }""", path)
    return SimpleNamespace(status=found["status"],json=lambda:found["data"])


def hit(page,path):
    t=time.monotonic()
    r=page.goto(BASE+path,wait_until="domcontentloaded",timeout=12000)
    assert r is not None
    return r.status,round(1000*(time.monotonic()-t))


def login(page,uk,pk):
    status,_=hit(page,"/admin/login/?next=/admin/monitoring/")
    assert status==200
    page.locator('input[name="username"]').fill(secrets[uk])
    page.locator('input[name="password"]').fill(secrets[pk])
    with page.expect_navigation(wait_until="domcontentloaded",timeout=12000):
        page.locator('button[type="submit"],input[type="submit"]').first.click()
    assert "/admin/login/" not in urlsplit(page.url).path


def same_origin(path):
    if path.startswith("/"):return path
    parsed=urlsplit(path)
    expected=urlsplit(BASE)
    assert parsed.scheme==expected.scheme and parsed.netloc==expected.netloc
    return parsed.path


with sync_playwright() as p:
    pin=os.environ["AMARIS_SHADOW_BROWSER_CERT_SPKI"]
    assert re.fullmatch(r"[A-Za-z0-9+/]{43}=",pin)
    proxy=os.environ["AMARIS_SHADOW_BROWSER_PROXY"]
    assert re.fullmatch(r"http://127\.0\.0\.1:[0-9]{4,5}",proxy)
    b=p.chromium.launch(proxy={"server":proxy},args=["--ignore-certificate-errors-spki-list="+pin])
    for viewport in ({"width":390,"height":844},{"width":1440,"height":900}):
        results={}
        print("STAGE_BROWSER_GATE_CHECKPOINT viewport",viewport["width"],flush=True)
        anon=b.new_context(viewport=viewport)
        anon_page=anon.new_page()
        for target in list(PATHS.values())+[""]:
            status,_=hit(anon_page,ROOT+target)
            assert status in (401,403) or same_origin(anon_page.url)=="/admin/login/",target
        status,_=hit(anon_page,"/airflow/")
        assert status in (401,403) or same_origin(anon_page.url)=="/admin/login/","anonymous Airflow"
        assert hit(anon_page,"/metrics")[0] in (403,404),"metrics must remain private"
        anon.close()
        staff=b.new_context(viewport=viewport)
        staff_page=staff.new_page()
        login(staff_page,"AMARIS_MONITOR_STAFF_USER","AMARIS_MONITOR_STAFF_PASSWORD")
        for target in list(PATHS.values())+[""]:
            assert hit(staff_page,ROOT+target)[0] in (401,403),target
        assert hit(staff_page,"/airflow/")[0] in (401,403),"staff Airflow"
        staff.close()
        ctx=b.new_context(viewport=viewport)
        page=ctx.new_page()
        login(page,"AMARIS_MONITOR_ADMIN_USER","AMARIS_MONITOR_ADMIN_PASSWORD")
        assert hit(page,"/admin/")[0]==200
        expect(page.get_by_role("heading",name="Admin workspace",exact=True)).to_be_visible()
        from urllib.parse import urljoin
        css=page.locator('link[rel="stylesheet"][href*="admin-workspace"]').first
        href=css.get_attribute("href")
        assert href and same_origin(urljoin(BASE,href)).startswith("/static/content/admin-workspace")
        assert page.evaluate("""async href => (await fetch(href,{credentials:'same-origin'})).ok""",href)
        with page.expect_navigation(wait_until="domcontentloaded",timeout=12000):
            page.locator("a.ama-hero-action").filter(has_text="Operations monitoring").click()
        expect(page.get_by_role("heading",name="Operations monitoring",exact=True)).to_be_visible()
        launch_nav=page.evaluate("""() => {
            const n=performance.getEntriesByType('navigation')[0];
            return {ttfbMs:Math.round(n.responseStart-n.startTime),
                    domContentLoadedMs:Math.round(n.domContentLoadedEventEnd-n.startTime)};
        }""")
        print("STAGE_BROWSER_GATE_CHECKPOINT redesign-launchpad-navigation",json.dumps(launch_nav,sort_keys=True),flush=True)
        for label,path in PATHS.items():
            if label not in {"Grafana","Prometheus","Flower"}:
                continue
            print("STAGE_BROWSER_GATE_CHECKPOINT admin",label,flush=True)
            link=page.locator(f'a[href="{ROOT+path}"]')
            t=time.monotonic()
            if label in {"Student workflows","Tutor workflows","Video requests"}:
                # These trackers have their own Admin navigation, not a
                # native-console shortcut from the monitoring directory.
                response=page.goto(BASE+ROOT+path,wait_until="domcontentloaded",timeout=12000)
            else:
                print("STAGE_BROWSER_GATE_CHECKPOINT shortcut-count",label,link.count(),flush=True)
                expect(link.first).to_be_visible()
                with page.expect_navigation(wait_until="domcontentloaded",timeout=12000) as nav:
                    link.first.click()
                response=nav.value
            assert response and response.status==200,label
            path_now=same_origin(page.url)
            assert path_now.startswith(ROOT+path) or path_now.rstrip("/")==(ROOT+path).rstrip("/"),label
            if label in {"Grafana","Prometheus","Flower"}:
                expect(page).to_have_title(re.compile(label,re.I),timeout=10000)
            elif label=="Airflow charts":
                expect(page.get_by_role("heading",name="Workflow execution",exact=True)).to_be_visible()
                expect(page.get_by_role("region",name="Airflow execution results")).to_be_visible()
            load_event=page.evaluate("""() => {
                const n=performance.getEntriesByType('navigation')[0];
                return Math.round(n.domContentLoadedEventEnd-n.startTime);
            }""")
            print("STAGE_BROWSER_GATE_CHECKPOINT native-console-navigation-ms",label,load_event,flush=True)
            if label=="Grafana":
                proof=api(page,ROOT+"grafana/api/dashboards/uid/amaris-stage-fresh")
                assert proof.status==200 and any(v.get("title")=="Live Django replicas" for v in proof.json()["dashboard"]["panels"])
            elif label=="Prometheus":
                proof=api(page,ROOT+"prometheus/api/v1/targets")
                assert proof.status==200 and sum(v.get("health")=="up" and v.get("labels",{}).get("environment")=="staging" for v in proof.json()["data"]["activeTargets"])>=2
            elif label=="Flower":
                proof=api(page,ROOT+"flower/api/workers?status=true")
                assert proof.status==200 and any(v is True for v in proof.json().values())
            results[label]=round(1000*(time.monotonic()-t))
            print("STAGE_BROWSER_GATE_CHECKPOINT passed",label,flush=True)
            assert hit(page,ROOT)[0]==200
        for text in ("ECS services","CloudWatch logs","CloudWatch alarms","X-Ray traces"):
            link=page.get_by_role("link",name=re.compile(re.escape(text),re.I)).first
            expect(link).to_be_visible()
            external=urlsplit(link.get_attribute("href"))
            assert external.scheme=="https" and external.hostname=="eu-north-1.console.aws.amazon.com"
        print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow",flush=True)
        airway=page.locator('a[href^="/airflow/"]').first
        expect(airway).to_be_visible()
        if airway.get_attribute("target")=="_blank":
            with ctx.expect_page(timeout=12000) as opened:
                airway.click()
            page=opened.value
            page.wait_for_load_state("domcontentloaded",timeout=12000)
        else:
            with page.expect_navigation(wait_until="domcontentloaded",timeout=12000):
                airway.click()
        assert same_origin(page.url).startswith("/airflow/")
        landing=page.evaluate("""() => {
            const n=performance.getEntriesByType('navigation')[0];
            const t=(document.body?.innerText || '').toLowerCase();
            return {status:n?.responseStatus || null, airflow:document.title.toLowerCase().includes('airflow'),
                error: ['bad gateway','forbidden','not found','service unavailable'].find(x=>t.includes(x)) || null,
                signIn:!!document.querySelector('input[name=password]')};
        }""")
        print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-landing",json.dumps(landing,sort_keys=True),flush=True)
        assert landing["status"] in (None,200,302), "Native Airflow landing failed before sign-in"
        user=page.locator('input[name="username"],input[id="username"]').first
        # A real operator only follows the Admin shortcut, then the
        # native UI's own Sign in link if shown. No direct URL fallback.
        try:
            expect(user).to_be_visible(timeout=7000)
        except AssertionError:
            visible_sign_in=page.get_by_role("link",name=re.compile(r"^(sign|log)\s*in$",re.I)).filter(visible=True).first
            if visible_sign_in.is_visible():
                href=visible_sign_in.get_attribute("href") or ""
                assert href and same_origin(href).startswith("/airflow/auth/login"),"Native sign-in link must remain on the protected origin"
                visible_sign_in.click()
            try:
                expect(user).to_be_visible(timeout=9000)
            except AssertionError:
                print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-launcher-did-not-show-sign-in",flush=True)
                raise
        print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-sign-in-found-from-Django-link",flush=True)
        password=page.locator('input[name="password"],input[id="password"]').first
        expect(user).to_be_visible(timeout=12000)
        user.fill(secrets["AMARIS_MONITOR_AIRFLOW_VIEWER_USER"])
        password.fill(secrets["AMARIS_MONITOR_AIRFLOW_VIEWER_PASSWORD"])
        form=password.locator("xpath=ancestor::form[1]")
        assert form.count()==1 and form.locator('input[name="csrf_token"]').count()==1
        # Only submit the documented native form to its own same-origin route.
        form_path=page.evaluate("""() => new URL(document.querySelector('input[name=password]').form.action).origin
            === location.origin ? new URL(document.querySelector('input[name=password]').form.action).pathname : null""")
        assert form_path in ("/airflow/auth/login", "/airflow/auth/login/"), "Unexpected native sign-in form target"
        denied=page.evaluate("""async (path) => {
            const res=await fetch(path,{method:'POST',credentials:'same-origin',referrerPolicy:'no-referrer',redirect:'manual'});
            return res.status;
        }""",form_path)
        assert denied==403,"Browser sign-in POST without referrer must be denied at the staging gateway"
        print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-untrusted-post-denied",flush=True)
        submit=form.locator('button[type="submit"],input[type="submit"]').first
        with page.expect_response(lambda r: r.request.method=="POST"
                and urlsplit(r.url).path==form_path, timeout=12000) as posted:
            submit.click()
        print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-login-post",posted.value.status,flush=True)
        # Report classifications, never the Location URL or any cookie value.
        location=urlsplit(posted.value.headers.get("location",""))
        print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-redirect-class",
            json.dumps({"relative":not location.netloc, "https":location.scheme=="https",
                "loopback":location.hostname in ("localhost","127.0.0.1"),
                "publicStaging":location.hostname in allowed,
                "internalHttpPort":location.port==8080,"protectedPath":location.path.startswith("/airflow/")},
                sort_keys=True),flush=True)
        assert posted.value.status==302 and location.path.startswith("/airflow/")
        assert not location.netloc or (location.scheme,location.netloc)==(parsed.scheme,parsed.netloc)

        try:
            page.wait_for_url(re.compile(r"/airflow/(?!auth/login)"),timeout=12000,wait_until="commit")
        except Exception:
            details=page.evaluate("""() => ({stillLogin:location.pathname.includes('/auth/login'),
                formVisible:!!document.querySelector('input[name=password]'),
                invalidCredentials:/invalid login|invalid credentials/i.test(document.body?.innerText || ''),
                csrfError:/csrf token|csrf validation/i.test(document.body?.innerText || '')})""")
            print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-login-result",json.dumps(details,sort_keys=True),flush=True)
            raise
        # Capture only phase/count/flag evidence; an Airflow redirect can
        # carry an authentication token, so never emit URLs or header values.
        current=same_origin(page.url)
        native={c["name"]:c for c in ctx.cookies([BASE+"/airflow/"]) if c["name"] in {"session","_token"}}
        print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-after-post",
            json.dumps({"isShell":current=="/airflow/", "isAuth":current.startswith("/airflow/auth/"),
                "landingHasAirflowTitle":"airflow" in page.title().lower(),
                "hasSession":"session" in native, "hasToken":"_token" in native},sort_keys=True),flush=True)
        assert "/auth/login" not in current
        # The native FAB redirect may land on a token exchange rather than
        # the SPA itself. Return to the native shell with the real same
        # browser session; no headers or authentication are injected.
        if current!="/airflow/":
            redirected=page
            page=ctx.new_page()
            redirected.close()
            status,_=hit(page,"/airflow/")
            assert status==200,"Authenticated native Airflow shell did not load"
        expect(page).to_have_title(re.compile("Airflow",re.I),timeout=12000)
        dags=api(page,"/airflow/api/v2/dags?limit=1")
        print("STAGE_BROWSER_GATE_CHECKPOINT native-Airflow-dags-http",dags.status,flush=True)
        assert dags.status==200 and isinstance(dags.json().get("dags"),list)
        cookies=ctx.cookies([BASE+"/airflow/"])
        native={cookie["name"]:cookie for cookie in cookies if cookie["name"] in {"session","_token"}}
        assert set(native)=={"session","_token"},"Both native Airflow cookies must apply to its UI"
        assert all(c["secure"] and c["path"]=="/airflow/" for c in native.values()),"Native cookies must be secure and path-scoped"
        assert api(page,"/airflow/execution").status in (403,404)
        print("STAGE_BROWSER_GATE_CHECKPOINT passed native-Airflow",flush=True)
        for label in ("Airflow charts","Student workflows","Tutor workflows","Video requests"):
            print("STAGE_BROWSER_GATE_CHECKPOINT auxiliary",label,flush=True)
            status,duration=hit(page,ROOT+PATHS[label])
            assert status==200,label
            if label=="Airflow charts":
                expect(page.locator("#af-panel")).to_be_visible()
                expect(page.get_by_role("heading",name="Workflow execution",exact=True)).to_be_visible()
            results[label]=duration
        print(json.dumps({"private_shadow_signed_in":True,"width":viewport["width"],"console_verification_and_tracker_navigation_ms":results,
          "django_staff_denied":True,"anonymous_denied":True,"native_airflow_viewer_logged_in":True},sort_keys=True))
        ctx.close()
    b.close()
