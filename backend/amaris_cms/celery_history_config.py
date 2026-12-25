import os

import dj_database_url

from .monitoring_databases import ca_file


def configure_celery_history(databases):
    """Add the dedicated ledger connection when the deployment supplies it."""
    if celery_history_url := os.getenv("CELERY_HISTORY_DATABASE_URL"):
        celery_history_db = dj_database_url.parse(celery_history_url, conn_max_age=60, conn_health_checks=True)
        if celery_history_db["ENGINE"] != "django.db.backends.postgresql":
            raise RuntimeError("Celery history requires a PostgreSQL database.")
        celery_history_db["OPTIONS"] = {
            "sslmode": "verify-full",
            "sslrootcert": ca_file(os.getenv("CELERY_HISTORY_CA_FILE", "")),
            "connect_timeout": 2,
            "options": "-c statement_timeout=1500",
        }
        databases["celery_history"] = celery_history_db
