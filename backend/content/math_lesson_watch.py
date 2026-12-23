"""Owner-only correction video progress. Browser playback is not an attendance or grading signal."""

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.crypto import salted_hmac
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from .math_activity_review import mark_on_hold
from .math_lesson_watch_models import MathLessonWatch as Watch
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_vault import scope_assets
from .math_tutor_views import MathTutorBase

MAX_MS = 30 * 60 * 1000
GAP_MS = 250


def fingerprint(student):
    return salted_hmac(
        "amaris-math-watch-recipient-v1", student.email.strip().casefold(), algorithm="sha256"
    ).hexdigest()


class WatchInput(serializers.Serializer):
    start_ms = serializers.IntegerField(min_value=0, max_value=MAX_MS)
    end_ms = serializers.IntegerField(min_value=0, max_value=MAX_MS)
    duration_ms = serializers.IntegerField(min_value=0, max_value=MAX_MS, default=0)
    ended = serializers.BooleanField(default=False)

    def validate(self, attrs):
        if attrs["start_ms"] >= attrs["end_ms"]:
            raise serializers.ValidationError("Playback interval must advance.")
        if attrs["duration_ms"] and attrs["end_ms"] > attrs["duration_ms"] + GAP_MS:
            raise serializers.ValidationError("Playback exceeds the media duration.")
        if attrs["ended"] and attrs["duration_ms"] < 1000:
            raise serializers.ValidationError("No final media duration was measured.")
        return attrs


def payload(watch):
    return {"prefix_ms": watch.prefix_ms if watch else 0, "finished": bool(watch and watch.finished_at)}


def record_playback(asset, values, email_hash, now):
    # Lock the asset first, so two tabs cannot race to create two progress rows.
    with transaction.atomic():
        Asset.objects.select_for_update().only("pk").get(pk=asset.pk)
        watch = Watch.objects.filter(asset=asset).first()
        if not watch:
            if values["start_ms"] > GAP_MS or values["end_ms"] > 6500:
                return None
            return Watch.objects.create(
                asset=asset,
                email_fingerprint=email_hash,
                started_at=now,
                last_advance_at=now,
                prefix_ms=values["end_ms"],
                duration_ms=values["duration_ms"],
            )
        if watch.finished_at:
            return watch
        reported_duration = values["duration_ms"]
        if watch.duration_ms and reported_duration and abs(watch.duration_ms - reported_duration) > 750:
            return watch
        duration = watch.duration_ms or reported_duration
        prefix = watch.prefix_ms
        endpoint = values["end_ms"]
        # A seek past the watched prefix is not continuous playback. Limit new
        # credit by wall time since the last change; duplicated pings add none.
        elapsed_ms = max(0, (now - watch.last_advance_at).total_seconds() * 1000)
        if (
            values["start_ms"] <= prefix + GAP_MS
            and endpoint > prefix
            and endpoint - prefix <= max(2500, elapsed_ms * 2.25 + 500)
        ):
            watch.prefix_ms = endpoint
            watch.last_advance_at = now
        if duration and endpoint > duration + 750:
            return watch
        if duration and not watch.duration_ms:
            watch.duration_ms = duration
        if (
            values["ended"]
            and duration >= 1000
            and endpoint >= duration - GAP_MS
            and values["start_ms"] <= prefix + GAP_MS
            and endpoint >= watch.prefix_ms - GAP_MS
            and watch.prefix_ms >= duration * 0.95
            and (now - watch.started_at).total_seconds() * 1000 >= duration * 0.40
        ):
            watch.finished_at = now
        if email_hash and email_hash != watch.email_fingerprint:
            watch.email_fingerprint = email_hash
        watch.save(update_fields=["prefix_ms", "last_advance_at", "finished_at", "email_fingerprint", "duration_ms"])
        return watch


@extend_schema(exclude=True)
class MathLessonWatchView(MathTutorBase):
    parser_classes = (JSONParser,)

    def lesson(self, asset_id):
        self.allow_feature()
        if not getattr(settings, "AMARIS_MATH_CLASSROOM_WATCH_ENABLED", False):
            raise NotFound()
        asset = get_object_or_404(
            scope_assets(Asset.objects.select_related("generation__activity"), self.student),
            pk=asset_id,
            kind=Asset.Kind.LESSON,
            status=Asset.Status.READY,
            mime__in=("video/mp4", "video/webm"),
            generation__student=self.student,
            generation__activity__student=self.student,
            generation__activity__status="final",
        )
        if mark_on_hold(asset.generation.activity):
            raise NotFound()
        return asset

    def get(self, request, asset_id):
        asset = self.lesson(asset_id)
        return Response(payload(Watch.objects.filter(asset=asset).first()))

    def post(self, request, asset_id):
        asset = self.lesson(asset_id)
        data = WatchInput(data=request.data)
        data.is_valid(raise_exception=True)
        is_test_identity = isinstance(request.auth, dict) and request.auth.get("provider") == "github-actions-oidc"
        email_hash = "" if is_test_identity else fingerprint(self.student)
        return Response(payload(record_playback(asset, data.validated_data, email_hash, timezone.now())))
