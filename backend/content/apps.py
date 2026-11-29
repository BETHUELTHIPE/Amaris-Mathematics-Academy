from django.apps import AppConfig


class ContentConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "content"
    verbose_name = "Academy content"

    def import_models(self):
        super().import_models()
        from . import chat_models, payment_models, tutor_finance_models, tutor_personnel_models, tutor_contract_models, subscription_models, subscription_report_models  # noqa: F401

    def ready(self):
        from . import chat_admin, payment_admin, schema, signals, tutor_finance_admin, tutor_personnel_admin, tutor_contract_admin, subscription_admin, subscription_report_admin  # noqa: F401
