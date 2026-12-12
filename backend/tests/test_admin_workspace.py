import json
import os
import statistics
from urllib.parse import urlsplit
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest import skipUnless
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import LiveServerTestCase, TestCase, override_settings
from django.urls import reverse

from content.models import Announcement


@override_settings(MONITORING_CONSOLE_ENABLED=True, MONITORING_GRAFANA_URL="http://127.0.0.1:3212")
class WorkspacePermissionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        people = get_user_model()
        cls.superuser = people.objects.create_superuser("workspace-admin")
        cls.staff = people.objects.create_user("workspace-publisher", is_staff=True)
        cls.staff.user_permissions.add(Permission.objects.get(content_type__app_label="content", codename="view_course"))

    def test_home_does_not_wait_for_private_monitor_health(self):
        self.client.force_login(self.superuser)
        with patch("amaris_cms.monitoring_admin.monitor_statuses", side_effect=AssertionError("blocking health probe")):
            response = self.client.get(reverse("admin:amaris_monitoring_home"), secure=True)
            self.assertContains(response, "Operations monitoring")
            self.assertContains(response, "Open Grafana")
            self.assertContains(response, "Checking")
            self.assertContains(response, "Native Airflow UI")

    def test_status_is_private_no_store_and_read_only(self):
        url = reverse("admin:amaris_monitoring_status")
        self.assertEqual(self.client.get(url, secure=True).status_code, 302)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url, secure=True).status_code, 403)
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.post(url, secure=True).status_code, 405)
        with patch("amaris_cms.monitoring_admin.monitor_statuses", return_value=[
            {"name":"grafana","title":"Grafana","configured":True,"status":"unavailable"}
        ]):
            response=self.client.get(url, secure=True)
        self.assertContains(response, "Unavailable")
        self.assertEqual(response["X-Amaris-Monitoring-Panel"], "1")
        self.assertIn("private",response["Cache-Control"])
        self.assertIn("no-store",response["Cache-Control"])

    def test_staff_no_monitoring_links_or_permission_expansion(self):
        self.client.force_login(self.staff)
        res=self.client.get(reverse("admin:index"),secure=True)
        self.assertContains(res,"Admin workspace")
        self.assertContains(res,reverse("admin:content_course_changelist"))
        self.assertNotContains(res,reverse("admin:amaris_monitoring_home"))
        self.assertNotContains(res,reverse("admin:content_payment_changelist"))


class MonitorFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        route = self.path.split("?")[0]
        tool = route.split("/")[3]
        data = b'{"worker": true}' if route.endswith("/api/workers") else (
            f"<title>{tool}</title><h1>{tool.capitalize()} read-only fixture</h1>".encode()
        )
        self.send_response(200)
        self.send_header("Content-Type", "application/json" if route.endswith("/api/workers") else "text/html")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


@skipUnless(os.environ.get("CHROME"),"Chromium is installed by the workspace acceptance job")
@override_settings(SECURE_SSL_REDIRECT=False,CSRF_COOKIE_SECURE=False,SESSION_COOKIE_SECURE=False,
                   AMARIS_ADMIN_AWS_REGION="eu-north-1",AIRFLOW_UI_ENABLED=True,
                   AIRFLOW_UI_URL="https://airflow-operator.example.test/airflow/")
class WorkspaceBrowserTests(LiveServerTestCase):
    def test_staff_journey_console_navigation_and_registered_page_inventory(self):
        from playwright.sync_api import expect, sync_playwright

        operator=get_user_model().objects.create_superuser("workspace-browser",password="fixture-secret-never-used-live")
        fixture=ThreadingHTTPServer(("127.0.0.1",0),MonitorFixture)
        Thread(target=fixture.serve_forever,daemon=True).start()
        self.addCleanup(fixture.server_close)
        self.addCleanup(fixture.shutdown)
        upstream=f"http://127.0.0.1:{fixture.server_port}"
        # Serve only synthetic monitoring responses; never hit external tooling or student records.
        output=Path(os.environ.get("AMARIS_ADMIN_EVIDENCE_DIR","/tmp/amaris-admin-evidence"))
        output.mkdir(parents=True,exist_ok=True)
        with override_settings(MONITORING_CONSOLE_ENABLED=True,MONITORING_GRAFANA_URL=upstream,
           MONITORING_PROMETHEUS_URL=upstream,MONITORING_FLOWER_URL=upstream,MONITORING_FLOWER_BASIC_AUTH=""):
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=os.environ["CHROME"],args=["--no-sandbox"])
                page=browser.new_page(viewport={"width":1440,"height":950})
                root=self.live_server_url
                page.goto(root+reverse("admin:index"))
                page.locator('input[name="username"]').fill("workspace-browser")
                page.locator('input[name="password"]').fill("fixture-secret-never-used-live")
                page.locator('input[name="password"]').press("Enter")
                expect(page.get_by_role("heading",name="Admin workspace")).to_be_visible()
                page.screenshot(path=str(output/"admin-workspace-desktop.png"), full_page=True)
                page.locator(".ama-hero").get_by_role("link",name="Operations monitoring").click()
                expect(page.get_by_text("Console status updated.")).to_be_visible()
                expect(page.get_by_text("Reachable",exact=True)).to_have_count(3)
                for tool in ("Grafana","Prometheus","Flower"):
                    page.get_by_role("link",name=f"Open {tool} (read-only)").click()
                    expect(page.get_by_role("heading",name=f"{tool} read-only fixture")).to_be_visible()
                    page.goto(root+reverse("admin:amaris_monitoring_home"))
                expect(page.get_by_role("link",name="Open Airflow UI")).to_have_attribute("href","https://airflow-operator.example.test/airflow/")
                expect(page.get_by_role("link",name="Open Airflow UI")).to_have_attribute("target","_blank")
                for label in ("ECS services","CloudWatch logs","CloudWatch alarms","X-Ray traces"):
                    expect(page.get_by_role("link",name=label,exact=False).first).to_have_attribute("target","_blank")
                for label, target in (("Student workflows","amaris_student_workflows"),
                                      ("Tutor workflows","amaris_tutor_workflows"),
                                      ("Video request tracker","amaris_video_workflow"),
                                      ("Live Airflow workflow runs","amaris_airflow_runs")):
                    with page.expect_navigation() as nav:
                        page.get_by_role("link",name=label,exact=True).last.click()
                    self.assertEqual(nav.value.status,200)
                    self.assertTrue(page.url.endswith(reverse(f"admin:{target}")))
                    page.goto(root+reverse("admin:amaris_monitoring_home"))
                expect(page.get_by_text("Console status updated.")).to_be_visible()
                page.screenshot(path=str(output/"admin-monitoring-desktop.png"),full_page=True)
                for width in (320,390,768):
                    page.set_viewport_size({"width":width,"height":860})
                    for route in ("admin:index","admin:amaris_monitoring_home","admin:content_announcement_changelist"):
                        page.goto(root+reverse(route))
                        if not page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"):
                            culprits=page.evaluate("""() => [...document.querySelectorAll("body *")]
                                .map(e => [e.tagName, String(e.className).slice(0,80), Math.round(e.getBoundingClientRect().right), e.scrollWidth, e.parentElement?.className, e.parentElement?.parentElement?.className])
                                .filter(r=>r[2]>innerWidth+2).sort((a,b)=>b[2]-a[2]).slice(0,12)""")
                            page.screenshot(path=str(output/f"overflow-{width}.png"))
                            self.fail((width,route,culprits))
                page.set_viewport_size({"width":390,"height":860})
                page.goto(root+reverse("admin:amaris_monitoring_home"))
                expect(page.get_by_text("Console status updated.")).to_be_visible()
                page.screenshot(path=str(output/"admin-monitoring-mobile.png"),full_page=True)
                measures=[]
                for model in admin.site._registry:
                    opts=model._meta
                    for action in ("changelist","add"):
                        url=reverse(f"admin:{opts.app_label}_{opts.model_name}_{action}")
                        start=time.monotonic()
                        response=page.request.get(root+url)
                        elapsed=round((time.monotonic()-start)*1000)
                        permitted=(200,403,404) if action=="add" else (200,)
                        self.assertIn(response.status,permitted,(url,response.status))
                        if response.status==200:
                            self.assertIn("<html",response.text().lower(),url)
                            self.assertNotIn("/login/",response.url)
                        if action=="add" and response.status!=200:
                            self.assertFalse(admin.site._registry[model].has_add_permission(
                                self._operator_request(operator)), (url,response.status,"unexpected refusal"))
                        measures.append({"path":url,"status":response.status,"ms":elapsed})
                times=sorted(v["ms"] for v in measures)
                p95=times[min(len(times)-1,int(len(times)*.95))]
                result={"routes":len(measures),"median_ms":statistics.median(times),"p95_ms":p95,
                        "slowest":sorted(measures,key=lambda v:v["ms"],reverse=True)[:5],
                        "pages":measures}
                (output/"admin-route-timings.json").write_text(json.dumps(result,indent=2))
                print("ADMIN_ROUTE_EVIDENCE",json.dumps({k:v for k,v in result.items() if k!="pages"}))
                self.assertLess(p95,1800,"Disposable database p95 budget exceeded")
                # A real admin form save, DB readback and edit, confined to this test database.
                page.set_viewport_size({"width":1440,"height":950})
                page.goto(root+reverse("admin:content_announcement_add"))
                page.locator("#id_title").fill("QA workspace announcement")
                page.locator("#id_message").fill("A synthetic staff work item")
                page.locator('input[name="_save"]').first.click()
                expect(page.locator("#result_list").get_by_role("link",name="QA workspace announcement",exact=True)).to_be_visible()
                item_path=urlsplit(page.locator("#result_list").get_by_role("link",name="QA workspace announcement",exact=True).get_attribute("href")).path
                self.assertRegex(item_path,r"/announcement/\d+/change/$")
                pk=int(item_path.split("/")[-3])
                page.goto(root+reverse("admin:content_announcement_change",args=[pk]))
                page.locator("#id_title").fill("QA workspace updated")
                page.locator('input[name="_save"]').first.click()
                expect(page.locator("#result_list").get_by_role("link",name="QA workspace updated",exact=True)).to_be_visible()
                browser.close()
        self.assertTrue(Announcement.objects.filter(pk=pk,title="QA workspace updated").exists())

    def _operator_request(self, operator):
        from django.test import RequestFactory
        req=RequestFactory().get("/")
        req.user=operator
        return req
