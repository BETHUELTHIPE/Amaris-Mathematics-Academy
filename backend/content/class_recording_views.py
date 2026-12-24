"""Private links to a class video, for the class's own student and tutor."""

from __future__ import annotations

from collections.abc import Iterable

from rest_framework import serializers, status
from rest_framework.response import Response

from .models import LiveClassRecording
from .services.live_class_recordings import watch_url, watchable_recordings


class ClassRecordingSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    started_at = serializers.DateTimeField()
    minutes = serializers.IntegerField()


class ClassRecordingLinkSerializer(serializers.Serializer):
    url = serializers.URLField()


def recording_rows(recordings: Iterable[LiveClassRecording]) -> list[dict]:
    return [{"id": item.pk, "started_at": item.started_at, "minutes": item.minutes} for item in recordings]


def recording_link(recording_id: int, **owner) -> Response:
    recording = watchable_recordings().filter(pk=recording_id, **owner).first()
    if recording is None:
        return Response({"detail": "Recording not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response({"url": watch_url(recording)}, headers={"Cache-Control": "private, no-store"})
