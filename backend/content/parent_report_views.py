"""The student's parent details, and the page where the parent agrees to the reports or stops them."""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .parent_report_models import ParentContact
from .services.parent_contacts import ParentContactError, answer, remove_parent, set_parent, short_name
from .student_views import StudentAPIView

Status = ParentContact.Status


class ParentInputSerializer(serializers.Serializer):
    name = serializers.CharField(min_length=2, max_length=120)
    email = serializers.EmailField(max_length=254)


class ParentStateSerializer(serializers.Serializer):
    is_adult = serializers.BooleanField(allow_null=True)
    status = serializers.ChoiceField(choices=("none", "waiting", "confirmed", "stopped"))
    name = serializers.CharField(allow_blank=True)
    email = serializers.CharField(allow_blank=True)
    can_change = serializers.BooleanField()


def _state(student):
    contact = ParentContact.objects.filter(student=student).exclude(status=Status.REMOVED).first()
    return {
        "is_adult": student.is_adult,
        "status": contact.status if contact else "none",
        "name": contact.name if contact else "",
        "email": contact.email if contact else "",
        "can_change": bool(student.is_adult or contact is None or contact.status != Status.CONFIRMED),
    }


class StudentParentView(StudentAPIView):
    @extend_schema(responses=ParentStateSerializer)
    def get(self, request):
        return Response(_state(self.student))

    @extend_schema(request=ParentInputSerializer, responses=ParentStateSerializer)
    def put(self, request):
        form = ParentInputSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        try:
            set_parent(self.student, form.validated_data["name"], form.validated_data["email"])
        except ParentContactError as exc:
            return Response({"detail": str(exc)}, status=409)
        return Response(_state(self.student))

    @extend_schema(responses=ParentStateSerializer)
    def delete(self, request):
        try:
            remove_parent(self.student)
        except ParentContactError as exc:
            return Response({"detail": str(exc)}, status=409)
        return Response(_state(self.student))


class ParentAnswerSerializer(serializers.Serializer):
    agrees = serializers.BooleanField()


class ParentPageSerializer(serializers.Serializer):
    student = serializers.CharField()
    parent = serializers.CharField()
    status = serializers.ChoiceField(choices=("waiting", "confirmed", "stopped"))


class ParentPageView(APIView):
    """Opened with the private link in the parent's email. It never shows anything the student did."""

    authentication_classes = ()
    permission_classes = (AllowAny,)
    # Every parent arrives through the website's own address, and the link cannot be guessed.
    throttle_classes = ()

    def contact(self, token):
        return get_object_or_404(
            ParentContact.objects.select_related("student").exclude(status=Status.REMOVED),
            token=token,
            student__is_active=True,
        )

    def page(self, contact):
        response = Response({"student": short_name(contact.student), "parent": contact.name, "status": contact.status})
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(responses=ParentPageSerializer)
    def get(self, request, token):
        return self.page(self.contact(token))

    @extend_schema(request=ParentAnswerSerializer, responses=ParentPageSerializer)
    def post(self, request, token):
        form = ParentAnswerSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        contact = self.contact(token)
        answer(contact, agrees=form.validated_data["agrees"])
        return self.page(contact)
