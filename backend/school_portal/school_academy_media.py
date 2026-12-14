"""Proxy private Academy video bytes; never expose a transferable object URL."""

import re
from typing import NamedTuple

import boto3
from asgiref.sync import sync_to_async
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.http import Http404, HttpResponse, StreamingHttpResponse

KEY = re.compile(r"academy-media/videos/[a-f0-9]{32}\.(mp4|m4v|webm)\Z")
RANGE = re.compile(r"bytes=([0-9]{0,15})-([0-9]{0,15})\Z")
BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\Z")
MIME = {"mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm"}
MAX_RANGE = 4 * 1024 * 1024
CHUNK = 256 * 1024


class Span(NamedTuple):
    first: int
    last: int

    @property
    def count(self):
        return self.last - self.first + 1


def asset_name(video):
    name = getattr(video, "aws_media_key", "") or (video.source_file.name if video.source_file else "")
    return name if KEY.fullmatch(name or "") else ""


def _span(header, size):
    match = RANGE.fullmatch(header)
    if not match or not any(match.groups()):
        return None
    lower, upper = match.groups()
    if not lower:
        length = int(upper)
        if length == 0:
            return None
        length = min(length, size)
        if length > MAX_RANGE:
            return None  # Never silently truncate a requested suffix to the wrong bytes.
        return Span(size - length, size - 1)
    first = int(lower)
    if not first < size:
        return None
    last = min(int(upper), size - 1) if upper else size - 1
    if last < first:
        return None
    return Span(first, min(last, first + MAX_RANGE - 1))


def _client():
    region = settings.SCHOOLS_ACADEMY_VIDEO_REGION
    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com",
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}, connect_timeout=4, read_timeout=18),
    )


class _SyncBytes:
    def __init__(self, body):
        self.body = body

    def __iter__(self):
        try:
            while block := self.body.read(CHUNK):
                yield block
        finally:
            self.close()

    def close(self):
        self.body.close()


class _AsyncBytes(_SyncBytes):
    def __iter__(self):
        raise TypeError("Use the asynchronous iterator")

    async def __aiter__(self):
        try:
            read = sync_to_async(self.body.read, thread_sensitive=False)
            while block := await read(CHUNK):
                yield block
        finally:
            await sync_to_async(self.close, thread_sensitive=False)()


def school_video_response(request, video):
    key = asset_name(video)
    bucket = settings.SCHOOLS_ACADEMY_VIDEO_BUCKET
    owner = settings.SCHOOLS_ACADEMY_VIDEO_OWNER
    region = settings.SCHOOLS_ACADEMY_VIDEO_REGION
    required_region = "eu-north-1" if settings.SCHOOLS_ACADEMY_SYNTHETIC_ONLY else "af-south-1"
    if not key or not BUCKET.fullmatch(bucket) or not re.fullmatch(r"[0-9]{12}", owner) or region != required_region:
        raise Http404
    args = {"Bucket": bucket, "Key": key, "ExpectedBucketOwner": owner}
    mime = MIME[key.rsplit(".", 1)[-1]]
    body = None
    try:
        client = _client()
        info = client.head_object(**args)
        size, etag = info["ContentLength"], info["ETag"]
        if not isinstance(size, int) or not size > 0 or not re.fullmatch(r'"[a-fA-F0-9-]{1,72}"', etag):
            raise Http404
        if info.get("ServerSideEncryption") not in {"AES256", "aws:kms", "aws:kms:dsse"}:
            raise Http404
        header = request.headers.get("Range")
        span = _span(header, size) if header is not None else None
        if header is not None and span is None:
            return HttpResponse(status=416, headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"})
        expected = span.count if span else size
        status = 206 if span else 200
        if request.method == "HEAD":
            response = HttpResponse(status=status, content_type=mime)
        else:
            args["IfMatch"] = etag
            if span:
                args["Range"] = f"bytes={span.first}-{span.last}"
            media = client.get_object(**args)
            body = media["Body"]
            if media.get("ContentLength") != expected:
                raise Http404
            if span and media.get("ContentRange") != f"bytes {span.first}-{span.last}/{size}":
                raise Http404
            stream = _AsyncBytes(body) if hasattr(request, "scope") else _SyncBytes(body)
            response = StreamingHttpResponse(stream, status=status, content_type=mime)
            body = None  # The response owns the stream after this point.
        response["Content-Length"] = str(expected)
        response["Accept-Ranges"] = "bytes"
        response["Content-Disposition"] = "inline"
        if span:
            response["Content-Range"] = f"bytes {span.first}-{span.last}/{size}"
        return response
    except (BotoCoreError, ClientError, KeyError, TypeError, ValueError):
        raise Http404 from None
    finally:
        if body is not None:
            body.close()
