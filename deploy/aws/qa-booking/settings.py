"""Private local files for a single disposable QA backend; not an ECS configuration."""
import os
from pathlib import Path

from amaris_cms.settings import *  # noqa: F403

assert os.environ.get("DATABASE_URL") == "postgres://qa:qa@student-e2e-db:5432/student_e2e"
assert not os.environ.get("AMARIS_HOMEWORK_S3_BUCKET")
STORAGES = dict(STORAGES)  # noqa: F405
for alias in ("homework_primary", "homework_secondary"):
    STORAGES[alias] = {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": Path("/app/media") / alias, "allow_overwrite": True},
    }

# Test only: exhaust the anonymous egress-IP quota without reducing the verified student's quota.
REST_FRAMEWORK = dict(REST_FRAMEWORK)  # noqa: F405
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = dict(REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"], anon="1/min")
