"""Write one line for each crashed page, so the staging log alarm can see it.

Django only prints these while DEBUG is on, so on a server a crashed page left no trace. Exception
messages are left out on purpose: they can hold e-mail addresses or other student details.
"""

import json
import logging
import traceback
from pathlib import Path

APP = Path(__file__).resolve().parent.parent


class CrashFilter(logging.Filter):
    """Keep crashes. A 503 is a page saying that a service is off or still starting."""

    def filter(self, record):
        return bool(record.exc_info) or getattr(record, "status_code", 500) == 500


class CrashFormatter(logging.Formatter):
    def format(self, record):
        request = getattr(record, "request", None)
        match = getattr(request, "resolver_match", None)
        line = {
            "level": record.levelname,
            "event": "page_crashed",
            "method": getattr(request, "method", None),
            "route": getattr(match, "route", None),
            "reference": getattr(request, "correlation_reference", None),
        }
        if record.exc_info and record.exc_info[0]:
            line["exception"] = record.exc_info[0].__name__
            frames = traceback.extract_tb(record.exc_info[2])
            ours = [f for f in frames if Path(f.filename).is_relative_to(APP) and "site-packages" not in f.filename]
            line["where"] = [f"{Path(f.filename).relative_to(APP)}:{f.lineno} {f.name}" for f in (ours or [])[-4:]] or [
                f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames[-1:]
            ]
        return json.dumps(line)


LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"crash": {"()": CrashFilter}},
    "formatters": {"crash": {"()": CrashFormatter}},
    "handlers": {
        "crash": {"class": "logging.StreamHandler", "level": "ERROR", "filters": ["crash"], "formatter": "crash"}
    },
    "loggers": {"django.request": {"handlers": ["crash"]}},
}
