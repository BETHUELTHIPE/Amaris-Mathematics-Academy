"""Isolated synthetic web -> task propagation scenario, invoked by tests/CI only."""

import json
import os
import types

from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from celery.signals import before_task_publish
from django.conf import settings
from django.http import JsonResponse
from django.test import Client
from django.urls import path
from opentelemetry import trace

from amaris_cms import celery_app
from amaris_cms.telemetry import flush_traces, trace_operation

ENTRYPOINT = os.environ.get("AMARIS_TEST_TELEMETRY_ENTRYPOINT", "wsgi")
if ENTRYPOINT == "asgi":
    from amaris_cms.asgi import application
else:
    from amaris_cms.wsgi import application

from content.services.live_classes import process_live_class_notification  # noqa: E402

published = {}
observed = {}


@before_task_publish.connect(weak=False)
def capture_headers(headers=None, **_kwargs):
    published.update(headers or {})


@celery_app.task(name="content.tasks.telemetry_test")
def synthetic_task(_private_argument):
    observed["consumer_trace"] = format(trace.get_current_span().get_span_context().trace_id, "032x")
    raise ValueError("synthetic-private-exception@example.invalid")


@trace_operation("booking.checkout")
def synthetic_view(_request, _private_id):
    observed["web_trace"] = format(trace.get_current_span().get_span_context().trace_id, "032x")
    synthetic_task.apply_async(args=["synthetic-private-argument@example.invalid"])
    # Consume the published trace headers with real Celery task execution signals.
    # A separate broker/worker is exercised by the optional live staging check.
    synthetic_task.apply(
        args=["synthetic-private-argument@example.invalid"],
        headers=dict(published),
        throw=False,
    )
    process_live_class_notification({}, gateway=None)
    return JsonResponse({"ok": True})


urls = types.ModuleType("synthetic_telemetry_urls")
urls.urlpatterns = [path("synthetic/<str:_private_id>/", synthetic_view)]
settings.ROOT_URLCONF = urls
settings.ALLOWED_HOSTS = ["testserver"]
settings.SECURE_SSL_REDIRECT = False
request_path = "/synthetic/synthetic-private-path/"
query = "token=synthetic-private-query"
headers = {
    "authorization": "Bearer synthetic-private-authorization",
    "cookie": "private=synthetic-private-cookie",
    "baggage": "email=synthetic-private-baggage@example.invalid",
    "traceparent": "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01",
    "tracestate": "test=synthetic-private-state",
}


async def asgi_status():
    scope = {
        "type": "http",
        "method": "GET",
        "path": request_path,
        "query_string": query.encode(),
        "headers": [(b"host", b"testserver"), *((k.encode(), v.encode()) for k, v in headers.items())],
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 50000),
        "http_version": "1.1",
    }
    connection = ApplicationCommunicator(application, scope)
    await connection.send_input({"type": "http.request", "body": b"", "more_body": False})
    response = await connection.receive_output(timeout=5)
    assert response["type"] == "http.response.start"
    await connection.receive_output(timeout=5)
    await connection.wait(timeout=5)
    return response["status"]


if ENTRYPOINT == "asgi":
    status = async_to_sync(asgi_status)()
else:
    status = Client().get(f"{request_path}?{query}", headers=headers).status_code
assert status == 200
assert observed["consumer_trace"] == observed["web_trace"]
assert "traceparent" in published and "baggage" not in published
assert flush_traces()
print(json.dumps(observed))
