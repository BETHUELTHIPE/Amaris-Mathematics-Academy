"""Exercise transient storage metadata failures without contacting a live provider."""
from pathlib import Path

from django.core.files.storage import FileSystemStorage
from amaris_cms.settings import *  # noqa: F401,F403

assert DATABASES["default"]["HOST"] == "video-qa-db"  # noqa: F405
assert DATABASES["default"]["NAME"] == "qa"  # noqa: F405

FAILURE = Path("/app/media/qa-video-metadata-unavailable")
RECOVERABLE = "qa-ready/recoverable.mp4"


class FaultInjectingPrivateStorage(FileSystemStorage):
    def size(self, name):
        if name == RECOVERABLE and FAILURE.exists():
            raise TimeoutError("Synthetic storage metadata timeout.")
        return super().size(name)


STORAGES = {
    **STORAGES,  # noqa: F405
    "student_private": {
        "BACKEND": "qa_video_storage_settings.FaultInjectingPrivateStorage",
        "OPTIONS": {"location": Path("/app/media/qa-student-private"), "allow_overwrite": True},
    },
}
