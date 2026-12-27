"""Several of a student's own reads in one request.

A dashboard page shows eight of them. Asked for one by one, each checks the student, counts against their
hourly limit and opens a database connection again, which cost more than the answers themselves.
"""

import logging

from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.response import Response

from .live_class_views import StudentUpcomingClassesView
from .parent_report_views import StudentParentView
from .school_account_views import StudentSchoolSharingView
from .school_views import StudentSchoolView
from .student_views import (
    StudentAPIView,
    StudentCoursesView,
    StudentCurriculumView,
    StudentNewYearView,
    StudentNotificationsView,
    StudentNumberView,
    StudentOrdersView,
)
from .video_request_views import VideoRequestListView

logger = logging.getLogger(__name__)

# Only reads that take no answers from the page and whose view allows every signed-in student.
READS = {
    "courses": StudentCoursesView,
    "curriculum": StudentCurriculumView,
    "live-classes/bookings": StudentUpcomingClassesView,
    "new-year": StudentNewYearView,
    "notifications": StudentNotificationsView,
    "number": StudentNumberView,
    "orders": StudentOrdersView,
    "parent": StudentParentView,
    "school": StudentSchoolView,
    "school-sharing": StudentSchoolSharingView,
    "video-requests": VideoRequestListView,
}


class StudentReadSerializer(serializers.Serializer):
    status = serializers.IntegerField()
    data = serializers.JSONField(allow_null=True)


class StudentReadsView(StudentAPIView):
    """Each read answers with its own status, so one that fails leaves the others alone."""

    @extend_schema(
        parameters=[OpenApiParameter("names", str, required=True, description="Names of the reads, with commas.")],
        responses=serializers.DictField(child=StudentReadSerializer()),
    )
    def get(self, request):
        names = set(request.query_params.get("names", "").split(","))
        if not names <= READS.keys():
            raise serializers.ValidationError({"names": "Choose from: " + ", ".join(READS)})
        return Response({name: self._read(name) for name in sorted(names)})

    def _read(self, name):
        view = READS[name]()
        view.request, view.args, view.kwargs, view.format_kwarg = self.request, (), {}, None
        try:
            view.check_permissions(self.request)
            answer = view.get(self.request)
        except (APIException, Http404) as exc:
            answer = view.handle_exception(exc)
        except Exception:  # Reported like any other fault, and the rest of the page still loads.
            logger.exception("student_read_failed", extra={"read": name})
            return {"status": 500, "data": None}
        return {"status": answer.status_code, "data": answer.data}
