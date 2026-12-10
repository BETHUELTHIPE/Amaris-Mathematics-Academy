"""Request-scoped S3 playback without handing signed playback URLs to browsers."""

import re
from contextlib import closing

from asgiref.sync import sync_to_async
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.handlers.asgi import ASGIRequest
from django.http import Http404, HttpResponse, StreamingHttpResponse

from .course_media import s3_client, valid_requested_video_key
from .video_multipart import MAX_OBJECT_SIZE

BYTE_RANGE = re.compile(r"bytes=(?:[0-9]{1,16}-[0-9]{0,16}|-[0-9]{1,16})")
CONTENT_RANGE = re.compile(r"bytes [0-9]+-[0-9]+/[0-9]+")


def check_requested_video_object(request_id, key):
    """Check object ownership, private encryption, media type and MP4 header."""
    if not settings.ACADEMY_MEDIA_BUCKET or not valid_requested_video_key(request_id, key):
        raise ValidationError("The private video is missing or does not belong to this request.")
    try:
        client = s3_client()
        head = client.head_object(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=key)
        if (
            head.get("ContentType") != "video/mp4"
            or head.get("ServerSideEncryption") != "AES256"
            or not 16 <= head.get("ContentLength", 0) <= MAX_OBJECT_SIZE
        ):
            raise ValidationError("The stored file is not a verified private MP4.")
        result = client.get_object(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=key, Range="bytes=0-15")
        with closing(result["Body"]) as body:
            header = body.read(16)
        if len(header) != 16 or header[4:8] != b"ftyp":
            raise ValidationError("The file is not an MP4 container.")
    except (BotoCoreError, ClientError, OSError, ValueError):
        raise ValidationError("Private S3 could not verify the video. Try again before marking it ready.") from None


def requested_video_response(request, request_id, key):
    if not settings.ACADEMY_MEDIA_BUCKET or not valid_requested_video_key(request_id, key):
        raise Http404("Private video unavailable.")
    params = {"Bucket": settings.ACADEMY_MEDIA_BUCKET, "Key": key}
    range_header = request.headers.get("Range")
    if range_header:
        if not BYTE_RANGE.fullmatch(range_header):
            return HttpResponse(status=416, headers={"Cache-Control": "private, no-store"})
        params["Range"] = range_header
    try:
        result = s3_client().get_object(**params)
    except ClientError as exc:
        if (exc.response.get("Error") or {}).get("Code") in {"416", "InvalidRange", "RequestedRangeNotSatisfiable"}:
            return HttpResponse(status=416, headers={"Cache-Control": "private, no-store"})
        raise Http404("Private video unavailable.") from None
    except (BotoCoreError, OSError, ValueError):
        raise Http404("Private video unavailable.") from None
    body = result["Body"]
    content_range = result.get("ContentRange", "")
    if (
        result.get("ContentType") != "video/mp4"
        or result.get("ServerSideEncryption") != "AES256"
        or not 0 < result.get("ContentLength", 0) <= MAX_OBJECT_SIZE
        or (range_header and not CONTENT_RANGE.fullmatch(content_range))
    ):
        body.close()
        raise Http404("Private video unavailable.")

    def stream():
        with closing(body):
            while chunk := body.read(128 * 1024):
                yield chunk

    async def async_stream():
        read = sync_to_async(body.read, thread_sensitive=False)
        try:
            while chunk := await read(128 * 1024):
                yield chunk
        finally:
            await sync_to_async(body.close, thread_sensitive=False)()

    headers = {
        "Cache-Control": "private, no-store",
        "Content-Disposition": "inline",
        "Content-Length": str(result["ContentLength"]),
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
    }
    if range_header:
        headers["Content-Range"] = content_range
    return StreamingHttpResponse(
        async_stream() if isinstance(request, ASGIRequest) else stream(),
        content_type="video/mp4",
        status=206 if range_header else 200,
        headers=headers,
    )
