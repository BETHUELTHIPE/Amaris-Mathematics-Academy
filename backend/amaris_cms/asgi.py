"""ASGI entrypoint for the Amaris Django backend."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")

from django.conf import settings  # noqa: E402

from amaris_cms.telemetry import instrument_asgi  # noqa: E402

_ = settings.INSTALLED_APPS
application = instrument_asgi(get_asgi_application())
