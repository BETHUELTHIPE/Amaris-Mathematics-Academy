"""Opt-in heartbeat for verified paid students in the AI Tutor workspace."""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from .math_tutor_presence_models import MathTutorPresence
from .math_tutor_views import MathTutorBase

TTL_SECONDS = 90
RECORD_RETENTION = timedelta(minutes=5)


class PresenceInput(serializers.Serializer):
    active = serializers.BooleanField(default=True)

    def to_internal_value(self, value):
        if isinstance(value, dict) and value.keys() - {"active"}:
            raise ValidationError({"non_field_errors": ["Only the opt-in workspace heartbeat is accepted."]})
        return super().to_internal_value(value)


@extend_schema(exclude=True)
class MathTutorPresenceView(MathTutorBase):
    parser_classes = (JSONParser,)

    def post(self, request):
        form = PresenceInput(data=request.data)
        form.is_valid(raise_exception=True)
        if not form.validated_data["active"]:
            # Withdrawal is available even if presence or paid access was switched off.
            MathTutorPresence.objects.filter(student_id=self.student.pk).delete()
            return Response(status=204)
        if not settings.AMARIS_MATH_TUTOR_PRESENCE_ENABLED:
            raise NotFound()
        self.allow_feature()
        MathTutorPresence.objects.update_or_create(
            student_id=self.student.pk,
            defaults={"last_seen": timezone.now()},
        )
        return Response(status=204)
