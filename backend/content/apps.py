from django.apps import AppConfig


class ContentConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "content"
    verbose_name = "Academy content"

    def import_models(self):
        super().import_models()
        from . import media_notification_models, payment_models, tutor_academic_models, tutor_finance_models  # noqa: F401

    def ready(self):
        from . import payment_admin, schema, signals, tutor_finance_admin  # noqa: F401
        from .services import media_upload_notices  # noqa: F401
