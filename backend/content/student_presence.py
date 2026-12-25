"""The website says here, once a minute, which page a signed-in student is looking at."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from .student_pages import note_page, page_of
from .student_views import StudentAPIView


class PresenceInput(serializers.Serializer):
    path = serializers.RegexField(r"^/[^?#\s]*$", max_length=400)


@extend_schema(exclude=True)
class StudentPresenceView(StudentAPIView):
    parser_classes = (JSONParser,)
    throttle_scope = "student_presence"

    def get_throttles(self):
        # Its own limit, so that staying on a page never uses up the student's other requests.
        return [ScopedRateThrottle()]

    def post(self, request):
        form = PresenceInput(data=request.data)
        form.is_valid(raise_exception=True)
        note_page(self.student, *page_of(form.validated_data["path"]))
        return Response(status=204)
