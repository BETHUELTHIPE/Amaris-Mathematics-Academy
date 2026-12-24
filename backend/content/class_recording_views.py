"""Private class videos: tutors upload them, and the class's own student and tutor watch them."""

from __future__ import annotations

from collections.abc import Iterable

from botocore.exceptions import BotoCoreError, ClientError
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .models import LiveClassRecording
from .services.live_class_recordings import (
    MAX_BYTES,
    RecordingError,
    begin_upload,
    finish_upload,
    hide_recording,
    watch_url,
    watchable_recordings,
)

PRIVATE = {"Cache-Control": "private, no-store"}


class ClassRecordingSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    saved_at = serializers.DateTimeField()


class ClassRecordingLinkSerializer(serializers.Serializer):
    url = serializers.URLField()


class RecordingUploadSerializer(serializers.Serializer):
    filename = serializers.CharField(max_length=255)
    size = serializers.IntegerField(min_value=1, max_value=MAX_BYTES)


class RecordingUploadStartedSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    url = serializers.URLField()
    headers = serializers.DictField(child=serializers.CharField())


class RecordingUploadThrottle(UserRateThrottle):
    scope = "class_recording_upload"
    rate = "30/hour"


def recording_rows(recordings: Iterable[LiveClassRecording]) -> list[dict]:
    return [{"id": item.pk, "saved_at": item.saved_at} for item in recordings]


def recording_link(recording_id: int, **owner) -> Response:
    recording = watchable_recordings().filter(pk=recording_id, **owner).first()
    if recording is None:
        return Response({"detail": "Recording not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response({"url": watch_url(recording)}, headers=PRIVATE)


def _refused(exc: RecordingError) -> Response:
    return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST, headers=PRIVATE)


class TutorRecordingUploadMixin:
    """Mixed into the tutor-only view, which proves who the tutor is."""

    throttle_classes = (RecordingUploadThrottle,)

    @extend_schema(
        operation_id="tutor_class_recording_upload_start",
        request=RecordingUploadSerializer,
        responses={201: RecordingUploadStartedSerializer},
    )
    def post(self, request, reference: str):
        serializer = RecordingUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            started = begin_upload(tutor=request.user, reference=reference, **serializer.validated_data)
        except RecordingError as exc:
            return _refused(exc)
        except (BotoCoreError, ClientError):
            return Response({"detail": "Video storage is temporarily unavailable."}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(started, status=status.HTTP_201_CREATED, headers=PRIVATE)


class TutorRecordingMixin:
    @extend_schema(responses={200: ClassRecordingLinkSerializer})
    def get(self, request, reference: str, recording_id: int):
        return recording_link(recording_id, booking__reference=reference, booking__slot__tutor=request.user)

    @extend_schema(
        operation_id="tutor_class_recording_upload_finish", request=None, responses={200: ClassRecordingSerializer}
    )
    def post(self, request, reference: str, recording_id: int):
        """The browser has sent the whole file."""
        try:
            recording = finish_upload(tutor=request.user, reference=reference, recording_id=recording_id)
        except RecordingError as exc:
            return _refused(exc)
        return Response(recording_rows([recording])[0], headers=PRIVATE)

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def delete(self, request, reference: str, recording_id: int):
        try:
            hide_recording(tutor=request.user, reference=reference, recording_id=recording_id)
        except RecordingError as exc:
            return _refused(exc)
        return Response({}, headers=PRIVATE)
