"""Note which private pages and files a student opened, for the progress report sent to their parent.

One row for each thing on each day, however often it is opened. Nothing the student types is kept.
"""

import logging

from django.core.cache import cache
from django.db import DatabaseError
from django.utils import timezone

from .models import StudentRecord
from .parent_report_models import StudentActivity
from .student_pages import OPENED as OPENED_FILES
from .student_pages import note_page

logger = logging.getLogger(__name__)
Kind = StudentActivity.Kind
OPENED = {
    "student-lesson": Kind.LESSON,
    "student-library-download": Kind.FILE,
    "student-textbook-file": Kind.FILE,
    "student-course-file": Kind.FILE,
    "student-class-recording": Kind.RECORDING,
    "video-request-video": Kind.VIDEO,
}


def note_activity(student, kind, item="", *, day=None):
    day = day or timezone.localdate()
    try:
        if not cache.add(f"student-activity:{student.pk}:{day}:{kind}:{item}", 1, timeout=24 * 3600):
            return
    except Exception:  # Without the cache every request asks the database, which keeps one row anyway.
        pass
    try:
        StudentActivity.objects.bulk_create(
            [StudentActivity(student=student, day=day, kind=kind, item=item[:420])], ignore_conflicts=True
        )
    except DatabaseError as exc:
        # A report that misses one page is better than a page that fails.
        logger.warning("student_activity_not_saved", extra={"error": type(exc).__name__})


class StudentActivityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # The student API puts the signed-in student on the request.
        student = getattr(getattr(request, "user", None), "student", None)
        if isinstance(student, StudentRecord) and response.status_code < 400:
            note_activity(student, Kind.VISIT)
            match = request.resolver_match
            kind = OPENED.get(match.url_name) if match and request.method == "GET" else None
            if kind:
                item = "/".join(str(value) for value in match.kwargs.values())
                note_activity(student, kind, item)
                if kind in OPENED_FILES:
                    try:
                        note_page(student, kind, item[:420])
                    except DatabaseError as exc:
                        logger.warning("student_page_not_saved", extra={"error": type(exc).__name__})
        return response
