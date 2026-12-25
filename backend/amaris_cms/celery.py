import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")

app = Celery("amaris_cms")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.conf.task_default_queue = "default"
app.conf.task_create_missing_queues = True
app.conf.task_routes = {
    "content.tasks.deliver_tutor_application_acknowledgements": {"queue": "notifications"},
    "content.tasks.reconcile_payments": {"queue": "critical"},
    "content.tasks.publish_scheduled_content": {"queue": "default"},
    "content.tasks.deliver_notification_outbox": {"queue": "notifications"},
    "content.tasks.deliver_transactional_email": {"queue": "notifications"},
    "content.tasks.deliver_live_class_confirmation": {"queue": "notifications"},
    "content.tasks.deliver_live_class_requests": {"queue": "notifications"},
    "content.tasks.deliver_changed_zoom_links": {"queue": "notifications"},
    "content.tasks.deliver_student_alerts": {"queue": "notifications"},
    "content.tasks.alert_payfast_payments": {"queue": "notifications"},
    "content.tasks.deliver_booking_admin_emails": {"queue": "notifications"},
    "content.tasks.remind_tutors_to_upload_recordings": {"queue": "notifications"},
    "content.tasks.deliver_live_class_reminder": {"queue": "notifications"},
    "content.tasks.deliver_video_request_notifications": {"queue": "notifications"},
    "content.tasks.expire_unpaid_video_requests": {"queue": "default"},
    "content.tasks.archive_invoice_pdf_task": {"queue": "notifications"},
    "content.tasks.archive_missing_invoice_pdfs": {"queue": "notifications"},
}
app.autodiscover_tasks()

# Register reliability hooks after Celery has loaded Django settings.
from amaris_cms import celery_history as _celery_history  # noqa: E402,F401
from amaris_cms import celery_signals as _celery_signals  # noqa: E402,F401
from amaris_cms import telemetry_signals as _telemetry_signals  # noqa: E402,F401


@app.task(name="amaris.telemetry.canary", ignore_result=True)
def telemetry_canary():
    """Emit one synthetic trace from the live worker without accessing customer data."""
    from opentelemetry import trace

    from amaris_cms.telemetry import log_worker_canary

    with trace.get_tracer("amaris.canary").start_as_current_span("telemetry.canary") as span:
        log_worker_canary(span)
