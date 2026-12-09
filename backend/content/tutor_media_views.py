"""Private tutor video submissions. Django Admin controls publication."""

import uuid
from pathlib import PurePosixPath
from urllib.error import URLError

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .media_notification_models import MediaUploadNotice
from .models import VideoAsset, VideoRequest
from .services.course_media import MAX_BYTES, REQUEST_SCOPE, begin_video_upload, enabled_providers, verify_video_upload
from .services.media_upload_notices import queue_media_upload_notices
from .services.requested_video_media import check_requested_video_object
from .tutor_views import TutorOnlyAPIView


class TutorMediaAPIView(TutorOnlyAPIView):
    parser_classes = (JSONParser,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class UploadStartThrottle(UserRateThrottle):
    scope = "tutor_media_start"
    rate = "20/hour"


class UploadStartSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(choices=("s3", "vimeo"))
    filename = serializers.CharField(max_length=255)
    title = serializers.CharField(max_length=180)
    size = serializers.IntegerField(min_value=1, max_value=MAX_BYTES)


class UploadFinishSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(choices=("s3", "vimeo"))
    submission = serializers.UUIDField()
    ticket = serializers.CharField(max_length=1800)


class TutorVideoSerializer(serializers.ModelSerializer):
    ready = serializers.BooleanField(source="is_live")

    class Meta:
        model = VideoAsset
        fields = ("id", "title", "provider", "ready")


class TutorVideoUploadView(TutorMediaAPIView):
    @extend_schema(
        responses=inline_serializer(
            name="TutorLessonVideos",
            fields={
                "providers": serializers.DictField(child=serializers.BooleanField()),
                "videos": TutorVideoSerializer(many=True),
            },
        )
    )
    def get(self, request):
        videos = VideoAsset.objects.filter(submitted_by=request.user).order_by("-created_at", "-id")[:25]
        return Response({"providers": enabled_providers(), "videos": TutorVideoSerializer(videos, many=True).data})


class TutorVideoUploadStartView(TutorMediaAPIView):
    throttle_classes = (UploadStartThrottle,)

    @extend_schema(request=UploadStartSerializer, responses=serializers.DictField)
    def post(self, request):
        serializer = UploadStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        submission = uuid.uuid4()
        try:
            payload = begin_video_upload(
                user_id=request.user.pk, asset_id=submission, scope="tutor", **serializer.validated_data
            )
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        except (BotoCoreError, ClientError, URLError, TimeoutError, ValueError):
            return Response(
                {"detail": "The upload provider is temporarily unavailable."}, status=status.HTTP_502_BAD_GATEWAY
            )
        return Response({**payload, "submission": submission}, status=status.HTTP_201_CREATED)


class TutorVideoUploadFinishView(TutorMediaAPIView):
    @extend_schema(request=UploadFinishSerializer, responses={200: TutorVideoSerializer, 201: TutorVideoSerializer})
    def post(self, request):
        serializer = UploadFinishSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ticket, submission, provider = (serializer.validated_data[key] for key in ("ticket", "submission", "provider"))
        existing = VideoAsset.objects.filter(pk=submission, submitted_by=request.user, provider=provider).first()
        if existing:
            return Response(TutorVideoSerializer(existing).data)
        try:
            reference, title = verify_video_upload(
                ticket, user_id=request.user.pk, asset_id=submission, provider=provider, scope="tutor"
            )
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        field = "aws_media_key" if provider == "s3" else "vimeo_video_id"
        with transaction.atomic():
            asset, created = VideoAsset.objects.get_or_create(
                pk=submission,
                defaults={"title": title, "provider": provider, "submitted_by": request.user, field: reference},
            )
            if asset.submitted_by_id != request.user.pk or asset.provider != provider:
                return Response(
                    {"detail": "The upload does not match this submission."}, status=status.HTTP_400_BAD_REQUEST
                )
            if created:
                queue_media_upload_notices(
                    kind=MediaUploadNotice.Kind.LESSON, record_id=asset.pk, upload_id=asset.pk, uploader=request.user
                )
        return Response(
            TutorVideoSerializer(asset).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )


UPLOAD_STATES = (
    VideoRequest.Status.TUTOR_ASSIGNED,
    VideoRequest.Status.RECORDING,
    VideoRequest.Status.PROCESSING,
)
REQUEST_UPLOAD_HINT = "No verified paid request is assigned to this tutor."


def _assigned_requests(user):
    return VideoRequest.objects.filter(
        assigned_tutor=user,
        gateway_verified_at__isnull=False,
        paid_at__isnull=False,
        amount__gt=0,
        ticket_number__isnull=False,
        status__in=(*UPLOAD_STATES, VideoRequest.Status.REVIEW, VideoRequest.Status.READY),
    ).exclude(ticket_number="")


class TutorAssignedVideoRequestSerializer(serializers.ModelSerializer):
    can_upload = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display")
    programme = serializers.CharField(source="get_programme_display")
    subject = serializers.CharField(source="get_subject_display")

    class Meta:
        model = VideoRequest
        fields = ("id", "topic", "programme", "subject", "level", "status", "status_label", "can_upload")

    def get_can_upload(self, item):
        return item.status in UPLOAD_STATES


class TutorRequestVideoListView(TutorMediaAPIView):
    @extend_schema(responses=inline_serializer(
        name="TutorRequestedVideoList",
        fields={
            "s3_enabled": serializers.BooleanField(),
            "requests": TutorAssignedVideoRequestSerializer(many=True),
        },
    ))
    def get(self, request):
        items = _assigned_requests(request.user).order_by("-updated_at", "-id")[:25]
        return Response({
            "s3_enabled": enabled_providers()["s3"],
            "requests": TutorAssignedVideoRequestSerializer(items, many=True).data,
        })


class RequestedVideoStartSerializer(serializers.Serializer):
    request_id = serializers.UUIDField()
    filename = serializers.CharField(max_length=255)
    size = serializers.IntegerField(min_value=16, max_value=MAX_BYTES)


class RequestedVideoFinishSerializer(serializers.Serializer):
    request_id = serializers.UUIDField()
    ticket = serializers.CharField(max_length=1800)


class TutorRequestVideoStartView(TutorMediaAPIView):
    throttle_classes = (UploadStartThrottle,)

    @extend_schema(request=RequestedVideoStartSerializer, responses=serializers.DictField)
    def post(self, request):
        serializer = RequestedVideoStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        args = serializer.validated_data
        item = _assigned_requests(request.user).filter(pk=args["request_id"], status__in=UPLOAD_STATES).first()
        if item is None:
            return Response({"detail": REQUEST_UPLOAD_HINT}, status=status.HTTP_404_NOT_FOUND)
        try:
            payload = begin_video_upload(
                user_id=request.user.pk, asset_id=item.pk, scope=REQUEST_SCOPE, provider="s3",
                filename=args["filename"], size=args["size"], title=item.topic,
            )
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        except (BotoCoreError, ClientError, URLError, TimeoutError, ValueError):
            return Response({"detail": "Private S3 is temporarily unavailable."}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(payload, status=status.HTTP_201_CREATED)


class TutorRequestVideoFinishView(TutorMediaAPIView):
    @extend_schema(request=RequestedVideoFinishSerializer, responses=TutorAssignedVideoRequestSerializer)
    def post(self, request):
        serializer = RequestedVideoFinishSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        args = serializer.validated_data
        items = _assigned_requests(request.user).filter(pk=args["request_id"])
        if not items.exists():
            return Response({"detail": REQUEST_UPLOAD_HINT}, status=status.HTTP_404_NOT_FOUND)
        try:
            key = verify_video_upload(
                args["ticket"], user_id=request.user.pk, asset_id=args["request_id"], provider="s3", scope=REQUEST_SCOPE
            )
            check_requested_video_object(args["request_id"], key)
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            item = items.select_for_update().first()
            if item is None:
                return Response({"detail": REQUEST_UPLOAD_HINT}, status=status.HTTP_404_NOT_FOUND)
            if item.status not in UPLOAD_STATES:
                if item.video_provider == VideoRequest.VideoProvider.S3 and item.video_external_id == key:
                    return Response(TutorAssignedVideoRequestSerializer(item).data)
                return Response({"detail": "The request already has a submission in review."}, status=status.HTTP_409_CONFLICT)
            item.video_provider = VideoRequest.VideoProvider.S3
            item.video_external_id = key
            item.status = VideoRequest.Status.REVIEW
            item.video_ready_at = None
            item.save(update_fields=("video_provider", "video_external_id", "status", "video_ready_at", "updated_at"))
            queue_media_upload_notices(
                kind=MediaUploadNotice.Kind.REQUESTED,
                record_id=item.pk,
                upload_id=uuid.UUID(PurePosixPath(key).stem),
                uploader=request.user,
            )
        return Response(TutorAssignedVideoRequestSerializer(item).data)
