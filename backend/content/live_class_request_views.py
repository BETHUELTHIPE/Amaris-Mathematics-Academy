"""Student booking requests for any time, and the tutor's answer."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response

from .live_class_views import LiveClassStudentAPIView
from .models import LIVE_CLASS_MAX_HOURS, TutorAvailabilitySlot
from .services.live_class_requests import (
    RequestError,
    TutorBusy,
    answer_request,
    bookable_tutors,
    change_zoom_link,
    request_live_class,
    tutor_name,
)
from .services.zoom_links import zoom_link_problem
from .tutor_views import TutorOnlyAPIView

PRIVATE = {"Cache-Control": "private, no-store"}


class BookableTutorSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class LiveClassRequestSerializer(serializers.Serializer):
    tutor_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    programme = serializers.ChoiceField(choices=TutorAvailabilitySlot.Programme.choices)
    subject = serializers.ChoiceField(choices=TutorAvailabilitySlot.Subject.choices)
    level = serializers.CharField(max_length=80, trim_whitespace=True)
    topic = serializers.CharField(min_length=2, max_length=180, trim_whitespace=True)
    starts_at = serializers.DateTimeField()
    duration_hours = serializers.IntegerField(min_value=1, max_value=LIVE_CLASS_MAX_HOURS)
    idempotency_key = serializers.RegexField(r"^[A-Za-z0-9_-]{8,64}$")
    recording_agreed = serializers.BooleanField(default=False)

    def validate_starts_at(self, value):
        return value.replace(second=0, microsecond=0)


class LiveClassRequestResponseSerializer(serializers.Serializer):
    booking_reference = serializers.CharField()
    status = serializers.CharField()


class TutorBusyResponseSerializer(serializers.Serializer):
    detail = serializers.CharField()
    suggested_times = serializers.ListField(child=serializers.DateTimeField())
    free_tutors = BookableTutorSerializer(many=True)


def _tutors(tutors):
    return [{"id": tutor.pk, "name": tutor_name(tutor)} for tutor in tutors]


class LiveClassRequestView(LiveClassStudentAPIView):
    @extend_schema(responses={200: BookableTutorSerializer(many=True)})
    def get(self, request):
        """Every active tutor, whatever they usually teach and whether or not they published times."""
        return Response(_tutors(bookable_tutors().order_by("first_name", "last_name", "pk")), headers=PRIVATE)

    @extend_schema(
        request=LiveClassRequestSerializer,
        responses={201: LiveClassRequestResponseSerializer, 409: TutorBusyResponseSerializer},
    )
    def post(self, request):
        if not request.user.has_registered_booking_name:
            raise serializers.ValidationError(
                {"detail": "Complete your registered first and last name before booking."}
            )
        serializer = LiveClassRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        try:
            booking = request_live_class(student=self.student, hours=values.pop("duration_hours"), **values)
        except TutorBusy as busy:
            return Response(
                {
                    "detail": busy.detail,
                    "suggested_times": busy.suggested_times,
                    "free_tutors": _tutors(busy.free_tutors),
                },
                status=status.HTTP_409_CONFLICT,
                headers=PRIVATE,
            )
        except RequestError as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc
        return Response(
            {"booking_reference": booking.reference, "status": booking.status},
            status=status.HTTP_201_CREATED,
            headers=PRIVATE,
        )


class TutorAnswerSerializer(serializers.Serializer):
    accept = serializers.BooleanField()
    zoom_join_url = serializers.URLField(max_length=200, required=False, allow_blank=True, default="")
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")

    def validate_zoom_join_url(self, value):
        if value and (problem := zoom_link_problem(value)):
            raise serializers.ValidationError(problem)
        return value


class TutorZoomLinkSerializer(serializers.Serializer):
    zoom_join_url = serializers.URLField(max_length=200)

    def validate_zoom_join_url(self, value):
        if problem := zoom_link_problem(value):
            raise serializers.ValidationError(problem)
        return value


class TutorBookingAnswerView(TutorOnlyAPIView):
    @extend_schema(request=TutorAnswerSerializer, responses={200: LiveClassRequestResponseSerializer})
    def post(self, request, reference: str):
        serializer = TutorAnswerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            booking = answer_request(tutor=request.user, reference=reference, **serializer.validated_data)
        except RequestError as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc
        if booking is None:
            return Response({"detail": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"booking_reference": booking.reference, "status": booking.status}, headers=PRIVATE)


class TutorBookingZoomLinkView(TutorOnlyAPIView):
    """Replace the link of an accepted or paid class. A paid student is emailed the new one."""

    @extend_schema(request=TutorZoomLinkSerializer, responses={200: TutorZoomLinkSerializer})
    def patch(self, request, reference: str):
        serializer = TutorZoomLinkSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            booking = change_zoom_link(tutor=request.user, reference=reference, **serializer.validated_data)
        except RequestError as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc
        if booking is None:
            return Response({"detail": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(serializer.validated_data, headers=PRIVATE)
