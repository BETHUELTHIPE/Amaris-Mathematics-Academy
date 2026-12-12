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
    b=p.chromium.launch()
    for viewport in ({"width":390,"height":844},{"width":1440,"height":900}):
        results={}
        anon=b.new_context(viewport=viewport)
        anon_page=anon.new_page()
        for target in list(PATHS.values())+[""]:
            status,_=hit(anon_page,ROOT+target)
            assert status in (401,403) or same_origin(anon_page.url)=="/admin/login/",target
        status,_=hit(anon_page,"/airflow/")
        assert status in (401,403) or same_origin(anon_page.url)=="/admin/login/","anonymous Airflow"
        assert anon.request.get(BASE+"/metrics",max_redirects=0).status in (403,404),"metrics must remain private"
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
        assert hit(page,ROOT)[0]==200
        for label,path in PATHS.items():
            link=page.locator(f'a[href="{ROOT+path}"]')
            expect(link.first).to_be_visible()
            t=time.monotonic()
            with page.expect_navigation(wait_until="domcontentloaded",timeout=12000) as nav:
                link.first.click()
            response=nav.value
            assert response and response.status==200,label
            path_now=same_origin(page.url)
            assert path_now.startswith(ROOT+path) or path_now.rstrip("/")==(ROOT+path).rstrip("/"),label
            if label in {"Grafana","Prometheus","Flower"}:
                expect(page).to_have_title(re.compile(label,re.I),timeout=10000)
            else:
                expect(page.get_by_role("heading").first).to_be_visible()
            if label=="Grafana":
                proof=ctx.request.get(BASE+ROOT+"grafana/api/dashboards/uid/amaris-stage-fresh",timeout=10000)
                assert proof.status==200 and any(v.get("title")=="Live Django replicas" for v in proof.json()["dashboard"]["panels"])
            elif label=="Prometheus":
                proof=ctx.request.get(BASE+ROOT+"prometheus/api/v1/targets",timeout=10000)
                assert proof.status==200 and sum(v.get("health")=="up" and v.get("labels",{}).get("environment")=="staging" for v in proof.json()["data"]["activeTargets"])>=2
            elif label=="Flower":
                proof=ctx.request.get(BASE+ROOT+"flower/api/workers?status=true",timeout=10000)
                assert proof.status==200 and any(v is True for v in proof.json().values())
            results[label]=round(1000*(time.monotonic()-t))
            assert hit(page,ROOT)[0]==200
        for text in ("ECS services","CloudWatch logs","CloudWatch alarms","X-Ray traces"):
            link=page.get_by_role("link",name=re.compile(re.escape(text),re.I)).first
            expect(link).to_be_visible()
            external=urlsplit(link.get_attribute("href"))
            assert external.scheme=="https" and external.hostname=="eu-north-1.console.aws.amazon.com"
        airway=page.locator('a[href^="/airflow/"]').first
        expect(airway).to_be_visible()
        with page.expect_navigation(wait_until="domcontentloaded",timeout=12000):
            airway.click()
        assert same_origin(page.url).startswith("/airflow/")
        user=page.locator('input[name="username"],input[id="username"]').first
        password=page.locator('input[name="password"],input[id="password"]').first
        expect(user).to_be_visible(timeout=12000)
        user.fill(secrets["AMARIS_MONITOR_AIRFLOW_VIEWER_USER"])
        password.fill(secrets["AMARIS_MONITOR_AIRFLOW_VIEWER_PASSWORD"])
        page.locator('button[type="submit"],input[type="submit"]').first.click()
        expect(page).to_have_title(re.compile("Airflow",re.I),timeout=12000)
        from pathlib import PurePosixPath
        assert "login" not in PurePosixPath(urlsplit(page.url).path).parts
        dags=ctx.request.get(BASE+"/airflow/api/v2/dags?limit=1",timeout=10000)
        assert dags.status==200 and isinstance(dags.json().get("dags"),list)
        assert ctx.request.get(BASE+"/airflow/execution",timeout=10000).status in (403,404)
        print(json.dumps({"width":viewport["width"],"native_routes_domcontentloaded_ms":results,
          "django_staff_denied":True,"anonymous_denied":True,"native_airflow_viewer_logged_in":True},sort_keys=True))
        ctx.close()
    b.close()
