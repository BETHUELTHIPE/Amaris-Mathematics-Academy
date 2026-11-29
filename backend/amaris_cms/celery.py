import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")

app = Celery("amaris_cms")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.conf.task_default_queue = "default"
app.conf.task_create_missing_queues = True
app.conf.task_routes = {
    "content.subscription_report_tasks.*": {"queue": "notifications"},
    "content.tutor_contract_tasks.*": {"queue": "notifications"},
    "content.tutor_personnel_tasks.*": {"queue": "notifications"},
    "content.whatsapp.dispatch_whatsapp_booking_notifications": {"queue": "notifications"},
    "feedback.tasks.*": {"queue": "notifications"},
    "content.tasks.deliver_tutor_application_acknowledgements": {"queue": "notifications"},
    "content.tasks.reconcile_payments": {"queue": "critical"},
    "content.tasks.publish_scheduled_content": {"queue": "default"},
    "content.tasks.deliver_notification_outbox": {"queue": "notifications"},
    "content.tasks.deliver_transactional_email": {"queue": "notifications"},
    "content.tasks.deliver_live_class_confirmation": {"queue": "notifications"},
    "content.tasks.deliver_live_class_reminder": {"queue": "notifications"},
    "content.tasks.deliver_video_request_notifications": {"queue": "notifications"},
    "content.tasks.expire_unpaid_video_requests": {"queue": "default"},
    "content.tasks.archive_invoice_pdf_task": {"queue": "notifications"},
    "content.tasks.archive_missing_invoice_pdfs": {"queue": "notifications"},
}
app.autodiscover_tasks()
app.conf.imports = tuple(app.conf.imports or ()) + ("content.whatsapp", "content.tutor_personnel_tasks", "content.tutor_contract_tasks", "content.subscription_report_tasks")

# Register reliability hooks after Celery has loaded Django settings.
from amaris_cms import celery_signals as _celery_signals  # noqa: E402,F401
