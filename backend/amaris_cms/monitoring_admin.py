"""Superuser operations dashboard and read-only proxy for optional private consoles."""

import json
import re
from http.client import HTTPException
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from django.conf import settings
from django.contrib.admin import AdminSite
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseNotAllowed, HttpResponseNotFound, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from .admin_sign_in import AmarisAdminSignInForm
from .airflow_client import AirflowUnavailable, get_workflow, get_workflow_tasks, is_configured, monitored_dags
from .celery_admin import task_inventory
from .celery_history import recent_runs
from .monitoring_status import TOOL_SPECS, is_private_monitoring_url, monitor_statuses, record_statuses

AWS_MONITORING_LINKS = (
    ("ECS services", "ecs", "/v2", "Running tasks, deployment history and service health."),
    ("CloudWatch logs", "cloudwatch", "/home#logsV2:log-groups", "Application and worker log groups."),
    ("CloudWatch alarms", "cloudwatch", "/home#alarmsV2:", "Alarm states and history for deployed services."),
    ("X-Ray traces", "cloudwatch", "/home#xray:traces/query", "HTTP request and Celery task traces."),
)

PROXY_PREFIX = "/admin/monitoring/"
HOME = "admin:amaris_monitoring_home"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_QUERY_BYTES = 256 * 1024
MAX_TABLE_QUERY_BYTES = 16 * 1024
GRAFANA_DATASOURCES = {"amaris-prometheus", "amaris-pg-staging", "amaris-pg-production", "__expr__"}


class _NoRedirect(urllib_request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _upstreams():
    return {
        "grafana": settings.MONITORING_GRAFANA_URL,
        "prometheus": settings.MONITORING_PROMETHEUS_URL,
        "flower": settings.MONITORING_FLOWER_URL,
    }


def _aws_monitoring_links():
    region = settings.AMARIS_ADMIN_AWS_REGION
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-[0-9]+", region):
        return []
    links = []
    for title, service, route, description in AWS_MONITORING_LINKS:
        path, _, fragment = route.partition("#")
        url = urllib_parse.urlunsplit(
            ("https", f"{region}.console.aws.amazon.com", f"/{service}{path}", f"region={region}", fragment)
        )
        links.append({"title": title, "url": url, "description": description})
    return links


def _airflow_ui_url():
    """An operator-supplied browser link. Django does not proxy Airflow or its credentials."""
    if not settings.AIRFLOW_UI_ENABLED:
        return ""
    value = settings.AIRFLOW_UI_URL
    if value == "/airflow/":
        return value
    if not value or len(value) > 512 or not re.fullmatch(r"[A-Za-z0-9:/._~-]+", value):
        return ""
    try:
        parsed = urllib_parse.urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return ""
    if (
        parsed.scheme != "https"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or "//" in parsed.path
        or any(segment in {".", ".."} for segment in parsed.path.split("/"))
    ):
        return ""
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+", hostname):
        return ""
    return value


class AmarisAdminSite(AdminSite):
    index_template = "admin/amaris_index.html"
    login_form = AmarisAdminSignInForm

    def get_app_list(self, request, app_label=None):
        apps = list(super().get_app_list(request, app_label))
        user = request.user
        if app_label is None and user.is_authenticated and user.is_active and user.is_staff and user.is_superuser:
            apps.append(
                {
                    "name": "Monitoring",
                    "app_label": "monitoring",
                    "app_url": reverse("admin:amaris_monitoring_home"),
                    "has_module_perms": True,
                    "models": [
                        {
                            "name": "Operations dashboard",
                            "object_name": "dashboard",
                            "admin_url": reverse("admin:amaris_monitoring_home"),
                            "perms": {"view": True},
                            "view_only": True,
                        },
                        {
                            "name": "Automated tasks",
                            "object_name": "automated-tasks",
                            "admin_url": reverse("admin:amaris_automated_tasks"),
                            "perms": {"view": True},
                            "view_only": True,
                        },
                    ],
                }
            )
        return apps

    def get_urls(self):
        extra = [
            path("automated-tasks/", self.admin_view(self.automated_tasks), name="amaris_automated_tasks"),
            path("airflow/", self.admin_view(self.airflow_home), name="amaris_airflow_home"),
            path("airflow/<slug:dag_id>/", self.admin_view(self.airflow_detail), name="amaris_airflow_detail"),
            path("operations/ai-tutor-live/", self.admin_view(self.ai_tutor_live), name="ai_tutor_live"),
            path("operations/ai-tutor-live/data/", self.admin_view(self.ai_tutor_live_data), name="ai_tutor_live_data"),
            path("monitoring/live-activity/", self.admin_view(self.live_activity), name="amaris_live_activity"),
            path(
                "monitoring/live-activity/data/",
                self.admin_view(self.live_activity_data),
                name="amaris_live_activity_data",
            ),
            path(
                "monitoring/live-activity/students/",
                self.admin_view(self.live_students_data),
                name="amaris_live_students_data",
            ),
            path(
                "monitoring/live-activity/students/<int:pk>/",
                self.admin_view(self.live_student),
                name="amaris_live_student",
            ),
            path(
                "monitoring/live-activity/students/<int:pk>/data/",
                self.admin_view(self.live_student_data),
                name="amaris_live_student_data",
            ),
            path(
                "monitoring/tutor-workflows/",
                self.admin_view(self.tutor_workflows),
                name="amaris_tutor_workflows",
            ),
            path(
                "monitoring/student-workflows/",
                self.admin_view(self.student_workflows),
                name="amaris_student_workflows",
            ),
            path(
                "monitoring/student-workflows/<slug:stream>/",
                self.admin_view(self.student_workflows),
                name="amaris_student_workflow_detail",
            ),
            path(
                "monitoring/video-requests/",
                self.admin_view(self.video_workflow),
                name="amaris_video_workflow",
            ),
            path(
                "monitoring/grafana/api/ds/query",
                self.admin_view(self.monitoring_query),
                name="amaris_monitoring_query",
            ),
            path(
                "monitoring/flower/tasks/datatable",
                self.admin_view(self.flower_task_table),
                name="amaris_flower_task_table",
            ),
            path(
                "monitoring/status/",
                self.admin_view(self.monitoring_status_panel),
                name="amaris_monitoring_status",
            ),
            path(
                "monitoring/",
                self.admin_view(self.monitoring_home),
                name="amaris_monitoring_home",
            ),
            path(
                "monitoring/airflow-runs/",
                self.admin_view(self.airflow_runs),
                name="amaris_airflow_runs",
            ),
            path(
                "monitoring/airflow-runs/panel/",
                self.admin_view(self.airflow_runs_panel),
                name="amaris_airflow_runs_panel",
            ),
            path(
                "monitoring/airflow-access/",
                never_cache(self.airflow_access),
                name="amaris_airflow_access",
            ),
            path(
                "monitoring/<slug:tool>/",
                self.admin_view(self.monitoring_console),
                name="amaris_monitoring_console",
            ),
            path(
                "monitoring/<slug:tool>/<path:subpath>",
                self.admin_view(self.monitoring_console),
                name="amaris_monitoring_proxy",
            ),
        ]
        return extra + super().get_urls()

    @staticmethod
    def _require_superuser(request):
        user = request.user
        if not (user.is_authenticated and user.is_active and user.is_staff and user.is_superuser):
            raise PermissionDenied("Monitoring is reserved for Django superusers.")

    def airflow_home(self, request):
        self._require_superuser(request)
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        configured = is_configured()
        if not configured:
            # Without an API token, the read-only run charts are the page that has data.
            has_charts = bool(settings.AIRFLOW_DASHBOARD_DATABASE_URL)
            return HttpResponseRedirect(reverse("admin:amaris_airflow_runs" if has_charts else HOME))
        workflows = []
        unavailable = False
        if configured:
            for dag_id in monitored_dags():
                try:
                    workflows.append(get_workflow(dag_id))
                except AirflowUnavailable:
                    unavailable = True
                    workflows.append({"dag_id": dag_id, "state": "unavailable"})
        return TemplateResponse(
            request,
            "admin/amaris_airflow.html",
            {
                **self.each_context(request),
                "title": "Airflow workflow monitoring",
                "airflow_configured": configured,
                "airflow_unavailable": unavailable,
                "workflows": workflows,
                "detail": None,
            },
        )

    def airflow_detail(self, request, dag_id):
        self._require_superuser(request)
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        if dag_id not in monitored_dags():
            return HttpResponseNotFound()
        if not is_configured():
            return HttpResponse("Airflow is not configured.", status=503)
        try:
            summary, tasks = get_workflow_tasks(dag_id)
        except AirflowUnavailable:
            return HttpResponse("Airflow is temporarily unavailable.", status=503)
        return TemplateResponse(
            request,
            "admin/amaris_airflow.html",
            {
                **self.each_context(request),
                "title": f"Airflow: {dag_id}",
                "airflow_configured": True,
                "airflow_unavailable": False,
                "workflows": [],
                "detail": summary,
                "tasks": tasks,
            },
        )

    def ai_tutor_live(self, request):
        self._require_superuser(request)
        from content.math_tutor_presence_admin import render_ai_tutor_live

        return render_ai_tutor_live(self, request)

    def ai_tutor_live_data(self, request):
        self._require_superuser(request)
        from content.math_tutor_presence_admin import render_ai_tutor_live

        return render_ai_tutor_live(self, request, data=True)

    def airflow_runs(self, request):
        return self._airflow_run_response(request, panel=False)

    def airflow_runs_panel(self, request):
        return self._airflow_run_response(request, panel=True)

    def _airflow_run_response(self, request, *, panel):
        self._require_superuser(request)
        if request.method not in {"GET", "HEAD"}:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        if not panel and not settings.AIRFLOW_DASHBOARD_DATABASE_URL:
            return HttpResponseRedirect(reverse(HOME))
        from .airflow_runs import report, snapshot

        audience = "tutor" if request.GET.get("audience") == "tutor" else "student"
        context = {
            **({} if panel else self.each_context(request)),
            "title": "Live Airflow workflow runs",
            "report": report(snapshot(), audience),
        }
        name = "amaris_airflow_runs_panel" if panel else "amaris_airflow_runs"
        response = TemplateResponse(request, f"admin/{name}.html", context)
        response["Cache-Control"] = "private, no-store"
        return response

    def live_activity(self, request):
        self._require_superuser(request)
        if request.method not in {"GET", "HEAD"}:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        from content.live_activity import DEFAULT_RANGE, RANGES, REFRESH_SECONDS

        chosen = request.GET.get("range")
        context = {
            **self.each_context(request),
            "title": "Live activity",
            "ranges": [(key, row[0]) for key, row in RANGES.items()],
            "chosen": chosen if chosen in RANGES else DEFAULT_RANGE,
            "refresh_seconds": REFRESH_SECONDS,
            "airflow_reader_configured": bool(settings.AIRFLOW_DASHBOARD_DATABASE_URL),
            "airflow_ui_url": _airflow_ui_url(),
        }
        response = TemplateResponse(request, "admin/amaris_live_activity.html", context)
        response["Cache-Control"] = "private, no-store"
        return response

    def live_activity_data(self, request):
        self._require_superuser(request)
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        from content.live_activity import live_activity

        response = JsonResponse(live_activity(request.GET.get("range", "")))
        response["Cache-Control"] = "private, no-store"
        return response

    def live_students_data(self, request):
        """The list of students. A search is sent in the body, because addresses are written to logs."""
        self._require_superuser(request)
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        from content.live_students import SHOWS, live_students

        show, page = request.POST.get("show"), request.POST.get("page", "")
        response = JsonResponse(
            live_students(
                request.POST.get("search", "")[:120],
                show if show in SHOWS else "all",
                int(page) if page.isdecimal() and len(page) < 7 else 1,
            )
        )
        response["Cache-Control"] = "private, no-store"
        return response

    def live_student(self, request, pk):
        self._require_superuser(request)
        if request.method not in {"GET", "HEAD"}:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        from content.live_activity import REFRESH_SECONDS
        from content.models import StudentRecord

        student = get_object_or_404(StudentRecord, pk=pk)
        context = {
            **self.each_context(request),
            "title": "Student activity",
            "student": student,
            "refresh_seconds": REFRESH_SECONDS,
        }
        response = TemplateResponse(request, "admin/amaris_live_student.html", context)
        response["Cache-Control"] = "private, no-store"
        return response

    def live_student_data(self, request, pk):
        self._require_superuser(request)
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        from content.live_students import live_student
        from content.models import StudentRecord

        try:
            before = parse_datetime(request.GET.get("before", ""))
        except ValueError:
            before = None
        student = get_object_or_404(StudentRecord, pk=pk)
        response = JsonResponse(live_student(student, before if before and before.tzinfo else None))
        response["Cache-Control"] = "private, no-store"
        return response

    def tutor_workflows(self, request):
        self._require_superuser(request)
        from content.tutor_workflow_admin import render_tutor_workflows

        return render_tutor_workflows(self, request)

    def student_workflows(self, request, stream=None):
        self._require_superuser(request)
        from content.student_workflow_admin import render_student_workflows

        return render_student_workflows(self, request, stream, airflow_ui_url=_airflow_ui_url())

    def video_workflow(self, request):
        self._require_superuser(request)
        from content.video_workflow_admin import render_video_workflow

        return render_video_workflow(self, request)

    def airflow_access(self, request):
        """Status-only gate for a trusted HTTPS reverse proxy, not Airflow SSO."""
        if request.method not in ("GET", "HEAD"):
            return HttpResponseNotAllowed(["GET", "HEAD"])
        user = request.user
        allowed = (
            user.is_authenticated and user.is_active and user.is_staff and user.is_superuser and bool(_airflow_ui_url())
        )
        return HttpResponse(status=204 if allowed else 403)

    def automated_tasks(self, request):
        self._require_superuser(request)
        if request.method not in ("GET", "HEAD"):
            return HttpResponseNotAllowed(["GET", "HEAD"])
        return TemplateResponse(
            request,
            "admin/amaris_automated_tasks.html",
            {
                **self.each_context(request),
                "title": "Automated tasks",
                "flower_enabled": settings.MONITORING_CONSOLE_ENABLED and bool(settings.MONITORING_FLOWER_URL),
                **task_inventory(live=request.method == "GET" and request.GET.get("live") == "1"),
                "history": recent_runs(request.GET) if request.method == "GET" else None,
            },
        )

    def monitoring_home(self, request):
        self._require_superuser(request)
        return TemplateResponse(
            request,
            "admin/amaris_monitoring.html",
            {
                **self.each_context(request),
                "title": "Monitoring and operations",
                "aws_monitoring_links": _aws_monitoring_links(),
                "airflow_ui_url": _airflow_ui_url(),
                "monitoring_services": [
                    {
                        "name": name,
                        "title": title,
                        "configured": bool(settings.MONITORING_CONSOLE_ENABLED and getattr(settings, setting, None)),
                        "status": (
                            "checking"
                            if settings.MONITORING_CONSOLE_ENABLED and getattr(settings, setting, None)
                            else "unconfigured"
                        ),
                    }
                    for name, title, setting, _ in TOOL_SPECS
                    if settings.MONITORING_CONSOLE_ENABLED
                ],
                "airflow_api_configured": is_configured(),
                "airflow_reader_configured": bool(settings.AIRFLOW_DASHBOARD_DATABASE_URL),
            },
        )

    def monitoring_status_panel(self, request):
        self._require_superuser(request)
        if request.method not in {"GET", "HEAD"}:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        response = TemplateResponse(
            request,
            "admin/amaris_monitoring_console_cards.html",
            {"monitoring_services": [*monitor_statuses(), *record_statuses()]},
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Amaris-Monitoring-Panel"] = "1"
        return response

    @staticmethod
    def _require_same_origin(request):
        try:
            origin = urllib_parse.urlsplit(request.headers.get("Origin") or request.headers.get("Referer", ""))
        except ValueError:
            raise PermissionDenied("Monitoring queries require the same origin.") from None
        if origin.scheme != request.scheme or origin.netloc != request.get_host():
            raise PermissionDenied("Monitoring queries require the same origin.")

    @csrf_exempt
    def flower_task_table(self, request):
        """Flower's task list asks for its rows with a POST. Flower answers a GET the same way, so pass that on."""
        self._require_superuser(request)
        if request.method != "POST":
            return self.monitoring_console(request, "flower", "tasks/datatable")
        self._require_same_origin(request)
        if request.content_type != "application/x-www-form-urlencoded":
            return HttpResponse(status=415)
        if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_TABLE_QUERY_BYTES:
            return HttpResponse(status=413)
        return self._proxy(request, "flower", "tasks/datatable", request.POST.urlencode())

    @csrf_exempt
    def monitoring_query(self, request):
        # Grafana's frontend does not know Django's CSRF token. This exemption
        # applies only to this read-only endpoint; require an exact same-origin
        # browser request below and never expose a state-changing API here.
        return self.monitoring_console(request, "grafana", "api/ds/query")

    def monitoring_console(self, request, tool, subpath=""):
        self._require_superuser(request)
        if not settings.MONITORING_CONSOLE_ENABLED:
            return HttpResponse("Monitoring is not configured.", status=503)
        query_post = request.method == "POST" and tool == "grafana" and subpath == "api/ds/query"
        if request.method != "GET" and not query_post:
            return HttpResponseNotAllowed(["GET"])

        body = None
        if query_post:
            self._require_same_origin(request)
            if request.content_type != "application/json":
                return HttpResponse(status=415)
            try:
                if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_QUERY_BYTES:
                    return HttpResponse(status=413)
                body = request.body
                if len(body) > MAX_QUERY_BYTES:
                    return HttpResponse(status=413)
                payload = json.loads(body)
            except (ValueError, UnicodeError):
                return HttpResponse(status=400)
            queries = payload.get("queries") if isinstance(payload, dict) else None
            if not isinstance(queries, list) or not 1 <= len(queries) <= 32:
                return HttpResponse(status=400)
            for query in queries:
                datasource = query.get("datasource") if isinstance(query, dict) else None
                if not isinstance(datasource, dict) or datasource.get("uid") not in GRAFANA_DATASOURCES:
                    return HttpResponse("Monitoring datasource is not allowed.", status=400)

        if len(request.META.get("QUERY_STRING", "")) > 4096:
            return HttpResponse(status=414)
        return self._proxy(request, tool, subpath, request.META.get("QUERY_STRING", ""), body)

    @staticmethod
    def _proxy(request, tool, subpath, query, body=None):
        if not settings.MONITORING_CONSOLE_ENABLED:
            return HttpResponse("Monitoring is not configured.", status=503)
        upstream = _upstreams().get(tool, "").rstrip("/")
        if not upstream:
            return HttpResponseNotFound()
        if not is_private_monitoring_url(upstream):
            return HttpResponse("Monitoring endpoint is not safely configured.", status=503)

        parts = subpath.split("/")
        if any(segment in {".", ".."} for segment in parts):
            return HttpResponseNotFound()

        if (tool, subpath) == ("prometheus", "api/v1/notifications/live"):
            # An endless stream, which this proxy cannot pass on. This answer tells the browser to stop asking.
            return HttpResponse(status=204)

        encoded_path = urllib_parse.quote(subpath, safe="/-._~")
        prefix = f"{PROXY_PREFIX}{tool}/"
        target = f"{upstream}{prefix}{encoded_path}"
        if query:
            target += f"?{query}"

        headers = {
            "Accept-Encoding": "identity",
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": request.get_host(),
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        # Docker Flower optionally retains internal HTTP basic authentication.
        # Only a server-held secret is forwarded, never browser credentials.
        if tool == "flower" and settings.MONITORING_FLOWER_BASIC_AUTH:
            import base64

            secret = base64.b64encode(settings.MONITORING_FLOWER_BASIC_AUTH.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {secret}"

        upstream_request = urllib_request.Request(
            target, data=body, headers=headers, method="GET" if body is None else "POST"
        )
        opener = urllib_request.build_opener(_NoRedirect())
        try:
            response = opener.open(upstream_request, timeout=10)
        except urllib_error.HTTPError as exc:
            response = exc
        except (urllib_error.URLError, TimeoutError, OSError):
            return HttpResponse("Monitoring service unavailable.", status=502)

        with response:
            status = response.status
            if status in (301, 302, 303, 307, 308):
                location = response.headers.get("Location", "")
                if location.startswith(prefix) and not location.startswith("//"):
                    result = HttpResponse(status=status)
                    result["Location"] = location
                    result["Cache-Control"] = "private, no-store"
                    return result
                return HttpResponse("Unsafe upstream redirect blocked.", status=502)

            if status >= 500:
                return HttpResponse("Monitoring service unavailable.", status=502)

            try:
                body = response.read(MAX_RESPONSE_BYTES + 1)
            except (HTTPException, OSError):  # it began to answer, then stopped
                return HttpResponse("Monitoring service unavailable.", status=502)
            if len(body) > MAX_RESPONSE_BYTES:
                return HttpResponse("Monitoring response too large.", status=502)
            content_type = response.headers.get("Content-Type", "application/octet-stream")

        result = HttpResponse(body, status=status, content_type=content_type)
        result["Cache-Control"] = "private, no-store"
        result["X-Content-Type-Options"] = "nosniff"
        result["Referrer-Policy"] = "same-origin"
        return result
