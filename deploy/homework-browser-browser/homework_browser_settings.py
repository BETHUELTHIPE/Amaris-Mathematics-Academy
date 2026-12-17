from amaris_cms.settings import *
from pathlib import Path
import os
base = Path(os.environ["RUNNER_TEMP"])
STORAGES = {
    **STORAGES,
    "homework_primary": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": base / "synthetic-homework-files", "allow_overwrite": False},
    },
}
