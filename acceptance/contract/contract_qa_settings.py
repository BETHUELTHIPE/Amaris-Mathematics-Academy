"""Strictly isolated acceptance settings; never load in staging or production."""
import os
from pathlib import Path
from urllib.parse import urlsplit

db = urlsplit(os.environ["DATABASE_URL"])
assert (db.scheme == "postgres" and db.hostname == "127.0.0.1" and db.path == "/amaris_contract_qa") or (
    db.scheme == "sqlite" and db.path.endswith("/amaris-contract-qa.sqlite3")
)
assert os.environ["SUPABASE_URL"] == "http://127.0.0.1:8899"
assert os.environ["EMAIL_HOST"] == "127.0.0.1"
assert os.environ["TUTOR_PERSONNEL_ADMIN_EMAIL"] == "contract-qa-admin@example.test"
from amaris_cms.settings import *  # noqa: E402,F403
root = Path(os.environ["CONTRACT_QA_STORE"])
assert root.is_absolute() and root.name.startswith("amaris-contract-")
STORAGES = dict(STORAGES)  # noqa: F405
for alias, path in (("tutor_personnel_primary", "primary"), ("tutor_personnel_secondary", "secondary")):
    STORAGES[alias] = {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": root / path},
    }
CELERY_BEAT_SCHEDULE = {
    "contract-qa-real-delivery": {
        **CELERY_BEAT_SCHEDULE["deliver-tutor-personnel-forms"],  # noqa: F405
        "schedule": 3.0,  # shorter test cadence, same task and queue
    }
}
