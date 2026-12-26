"""Find a school while registering, and change it later."""

from django.db import transaction
from django.db.models import Case, IntegerField, Value, When
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import School, StudentRecord
from .school_list import plain, search_words
from .student_views import StudentAPIView

FOUND = 12


class SchoolSearchSerializer(serializers.Serializer):
    q = serializers.CharField(min_length=2, max_length=120)
    province = serializers.CharField(max_length=160, required=False, allow_blank=True)


class SchoolSerializer(serializers.ModelSerializer):
    place = serializers.CharField(read_only=True)

    class Meta:
        model = School
        fields = ("code", "name", "place")


def find_schools(query, province=""):
    """Schools with every word of the search. Those in the student's province come first."""
    words = search_words(query)
    if not words:
        return School.objects.none()
    schools = School.objects.filter(is_active=True)
    for word in words:
        schools = schools.filter(search_text__contains=word)
    return schools.annotate(
        elsewhere=Case(When(province=province, then=Value(0)), default=Value(1), output_field=IntegerField()),
        inside=Case(
            When(search_text__startswith=plain(query), then=Value(0)),
            When(search_text__startswith=words[0], then=Value(1)),
            default=Value(2),
            output_field=IntegerField(),
        ),
    ).order_by("elsewhere", "inside", "name", "pk")[:FOUND]


@method_decorator(cache_page(3600, cache="public_content", key_prefix="public-schools-v1"), name="dispatch")
class SchoolSearchView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(parameters=[SchoolSearchSerializer], responses=SchoolSerializer(many=True))
    def get(self, request):
        search = SchoolSearchSerializer(data=request.query_params)
        search.is_valid(raise_exception=True)
        found = find_schools(search.validated_data["q"], search.validated_data.get("province", ""))
        return Response(SchoolSerializer(found, many=True).data)


class StudentSchoolSerializer(serializers.Serializer):
    name = serializers.CharField(min_length=2, max_length=120)
    code = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    place = serializers.CharField(read_only=True)


class StudentSchoolView(StudentAPIView):
    def _state(self):
        school = self.student.school
        return Response(
            {
                "name": self.student.institution,
                "code": school.code if school else "",
                "place": school.place if school else "",
            }
        )

    @extend_schema(responses=StudentSchoolSerializer)
    def get(self, request):
        return self._state()

    @extend_schema(request=StudentSchoolSerializer, responses=StudentSchoolSerializer)
    def post(self, request):
        serializer = StudentSchoolSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        school = School.objects.filter(code=values["code"], is_active=True).first() if values["code"] else None
        if values["code"] and not school:
            raise serializers.ValidationError({"code": "Choose a school from the list, or type its name."})
        with transaction.atomic():
            student = StudentRecord.objects.select_for_update().get(pk=self.student.pk)
            student.school = school
            student.institution = school.name if school else " ".join(values["name"].split())
            student.save(update_fields=["school", "institution", "updated_at"])
        self.student.refresh_from_db(fields=("school", "institution"))
        return self._state()
