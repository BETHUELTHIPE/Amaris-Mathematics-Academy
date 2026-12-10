"""Private tutor video submissions. Django Admin controls publication."""

import uuid
from urllib.error import URLError

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .models import VideoAsset, VideoRequest
from .services.course_media import MAX_BYTES, REQUEST_SCOPE, begin_video_upload, enabled_providers, verify_video_upload
from .services.requested_video_media import check_requested_video_object
from .services.video_multipart import (
    MAX_OBJECT_SIZE,
    MAX_SIGN_BATCH,
    begin_multipart,
    cancel_multipart,
    complete_multipart,
    sign_multipart_parts,
)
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
        asset, created = VideoAsset.objects.get_or_create(
            pk=submission,
            defaults={"title": title, "provider": provider, "submitted_by": request.user, field: reference},
        )
        if asset.submitted_by_id != request.user.pk or asset.provider != provider:
            return Response(
                {"detail": "The upload does not match this submission."}, status=status.HTTP_400_BAD_REQUEST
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
        return Response(TutorAssignedVideoRequestSerializer(item).data)


class TutorMultipartStartSerializer(serializers.Serializer):
    request_id = serializers.UUIDField(required=False)
    filename = serializers.CharField(max_length=255)
    title = serializers.CharField(max_length=180, required=False)
    size = serializers.IntegerField(min_value=1, max_value=MAX_OBJECT_SIZE)


class TutorMultipartTicketSerializer(serializers.Serializer):
    asset_id = serializers.UUIDField()
    ticket = serializers.CharField(max_length=3800)


class TutorMultipartPartsSerializer(TutorMultipartTicketSerializer):
    numbers = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        min_length=1,
        max_length=MAX_SIGN_BATCH,
    )


class TutorMultipartSignThrottle(UserRateThrottle):
    scope = "tutor_multipart_sign"
    rate = "2000/hour"


class TutorVideoMultipartView(TutorMediaAPIView):
    requested = False

    def get_throttles(self):
        operation = self.kwargs.get("operation")
        if operation == "start":
            return [UploadStartThrottle()]
        return [TutorMultipartSignThrottle()]

    def _begin(self, request, scope):
        serializer = TutorMultipartStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        title = values.get("title")
        if self.requested:
            item = _assigned_requests(request.user).filter(
                pk=values.get("request_id"), status__in=UPLOAD_STATES,
            ).first()
            if item is None:
                return Response({"detail": REQUEST_UPLOAD_HINT}, status=status.HTTP_404_NOT_FOUND)
            asset = item.pk
            title = item.topic
        else:
            asset = uuid.uuid4()
            if not title:
                raise ValidationError("Provide a lesson title.")
        plan = begin_multipart(
            user_id=request.user.pk, asset_id=asset, scope=scope,
            filename=values["filename"], size=values["size"], title=title,
        )
        return Response({**plan, "asset_id": asset}, status=status.HTTP_201_CREATED)

    def _record_course(self, request, asset, result):
        video, _ = VideoAsset.objects.get_or_create(
            pk=asset,
            defaults={
                "title": result["title"], "provider": VideoAsset.Provider.S3,
                "submitted_by": request.user, "aws_media_key": result["key"],
            },
        )
        if (
            video.submitted_by_id != request.user.pk
            or video.provider != VideoAsset.Provider.S3
            or video.aws_media_key != result["key"]
        ):
            raise ValidationError("The upload does not match this lesson.")
        return Response(TutorVideoSerializer(video).data)

    def _record_request(self, request, asset, result):
        key = result["key"]
        check_requested_video_object(asset, key)
        with transaction.atomic():
            item = _assigned_requests(request.user).select_for_update().filter(pk=asset).first()
            if item is None:
                return Response({"detail": REQUEST_UPLOAD_HINT}, status=status.HTTP_404_NOT_FOUND)
            if item.status not in UPLOAD_STATES:
                if item.video_provider == VideoRequest.VideoProvider.S3 and item.video_external_id == key:
                    return Response(TutorAssignedVideoRequestSerializer(item).data)
                return Response(
                    {"detail": "The request already has a submission in review."}, status=status.HTTP_409_CONFLICT,
                )
            item.video_provider = VideoRequest.VideoProvider.S3
            item.video_external_id = key
            item.status = VideoRequest.Status.REVIEW
            item.video_ready_at = None
            item.save(update_fields=("video_provider", "video_external_id", "status", "video_ready_at", "updated_at"))
        return Response(TutorAssignedVideoRequestSerializer(item).data)

    @extend_schema(responses=serializers.DictField)
    def post(self, request, operation):
        scope = REQUEST_SCOPE if self.requested else "tutor"
        try:
            if operation == "start":
                return self._begin(request, scope)
            if operation not in {"sign-parts", "complete", "cancel"}:
                return Response(status=status.HTTP_404_NOT_FOUND)
            cls = TutorMultipartPartsSerializer if operation == "sign-parts" else TutorMultipartTicketSerializer
            serializer = cls(data=request.data)
            serializer.is_valid(raise_exception=True)
            values = serializer.validated_data
            args = {"user_id": request.user.pk, "asset_id": values["asset_id"], "scope": scope}
            if operation == "cancel":
                cancel_multipart(values["ticket"], **args)
                return Response({"cancelled": True})
            if self.requested:
                items = _assigned_requests(request.user).filter(pk=values["asset_id"])
                if operation == "sign-parts":
                    items = items.filter(status__in=UPLOAD_STATES)
                if not items.exists():
                    return Response({"detail": REQUEST_UPLOAD_HINT}, status=status.HTTP_404_NOT_FOUND)
            if operation == "sign-parts":
                return Response({"parts": sign_multipart_parts(values["ticket"], numbers=values["numbers"], **args)})
            result = complete_multipart(values["ticket"], **args)
            if self.requested:
                return self._record_request(request, values["asset_id"], result)
            return self._record_course(request, values["asset_id"], result)
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        except (BotoCoreError, ClientError, URLError, TimeoutError):
            return Response(
                {"detail": "Private S3 could not finish this step. Retry the remaining upload."},
                status=status.HTTP_502_BAD_GATEWAY,
            )
