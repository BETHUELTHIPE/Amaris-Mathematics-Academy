"""Authenticated Zoom join evidence; never infer absence from missing events."""

import hashlib
import hmac
import json
import os
import re
import time
from urllib.parse import urlsplit

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import LiveClassBooking
from .services.zoom_links import is_zoom_host
from .tutor_academic_models import TutorAcademicRecord, TutorZoomPresence
from .tutor_views import TUTOR_GROUP


def meeting_id(url):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or not is_zoom_host(host):
            return None
        match = re.fullmatch(r"/j/(\d{9,11})/?", parsed.path)
        return match.group(1) if match else None
    except ValueError:
        return None


def signed_digest(secret, message):
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def tutor_presence_enabled():
    return os.getenv("ZOOM_TUTOR_PRESENCE_ENABLED", "").strip().lower() == "true"


def record_tutor_presence(event, participant, email, meeting, happened_at, present):
    # An email alone may be registration data. Also require Zoom's authenticated user ID to match the meeting host.
    host = event.get("host_id")
    if (
        not tutor_presence_enabled()
        or not isinstance(host, str)
        or not host
        or participant.get("participant_user_id") != host
    ):
        return
    with transaction.atomic():
        possible = (
            LiveClassBooking.objects.select_for_update(of=("self",))
            .filter(
                slot__tutor__email__iexact=email,
                slot__tutor__is_active=True,
                slot__tutor__groups__name=TUTOR_GROUP,
                slot__starts_at__lte=happened_at,
                slot__ends_at__gt=happened_at,
                slot__zoom_join_url__contains=meeting,
                gateway_verified_at__isnull=False,
                amount__gt=0,
                status=LiveClassBooking.Status.CONFIRMED,
            )
            .select_related("slot")
        )
        matches = [booking for booking in possible if meeting_id(booking.slot.zoom_join_url) == meeting]
        if len(matches) != 1:
            return
        booking = matches[0]
        record, created = TutorZoomPresence.objects.get_or_create(
            booking=booking,
            defaults={"tutor_id": booking.slot.tutor_id, "changed_at": happened_at, "present": present},
        )
        # Keep the latest event, preferring a departure when Zoom reports equal timestamps.
        if not created and (
            happened_at > record.changed_at or (happened_at == record.changed_at and record.present and not present)
        ):
            record.tutor_id = booking.slot.tutor_id
            record.changed_at = happened_at
            record.present = present
            record.save(update_fields=["tutor", "changed_at", "present"])


class ZoomAttendanceWebhook(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(exclude=True)
    def post(self, request):
        secret = os.getenv("ZOOM_ATTENDANCE_WEBHOOK_SECRET", "")
        account = os.getenv("ZOOM_ATTENDANCE_ACCOUNT_ID", "")
        if not secret or not account:
            return Response(status=503)
        raw = request.body
        if len(raw) > 64 * 1024:
            return Response(status=413)
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, UnicodeError):
            return Response(status=400)
        if data.get("event") == "endpoint.url_validation":
            payload = data.get("payload")
            token = payload.get("plainToken") if isinstance(payload, dict) else None
            if not isinstance(token, str) or not 1 <= len(token) <= 256:
                return Response(status=400)
            return Response({"plainToken": token, "encryptedToken": signed_digest(secret, token.encode())})
        stamp = request.headers.get("x-zm-request-timestamp", "")
        signature = request.headers.get("x-zm-signature", "")
        if not stamp.isdecimal() or len(stamp) > 12 or abs(time.time() - int(stamp)) > 300:
            return Response(status=403)
        expected = "v0=" + signed_digest(secret, b"v0:" + stamp.encode() + b":" + raw)
        if not hmac.compare_digest(signature, expected):
            return Response(status=403)
        event_type = data.get("event")
        if event_type not in ("meeting.participant_joined", "meeting.participant_left"):
            return Response(status=204)
        try:
            payload = data["payload"]
            event = payload["object"]
            participant = event["participant"]
            email = participant["email"].strip().lower()
            is_join = event_type == "meeting.participant_joined"
            joined = parse_datetime(participant["join_time" if is_join else "leave_time"])
            identifier = str(event["id"])
            if payload["account_id"] != account:
                return Response(status=403)
        except (KeyError, TypeError, AttributeError, ValueError):
            return Response(status=204)
        if not email or joined is None or timezone.is_naive(joined) or not re.fullmatch(r"\d{9,11}", identifier):
            return Response(status=204)
        if joined > timezone.now():
            return Response(status=204)
        record_tutor_presence(event, participant, email, identifier, joined, is_join)
        if not is_join:
            return Response(status=204)
        with transaction.atomic():
            candidates = (
                LiveClassBooking.objects.select_for_update()
                .filter(
                    student__email__iexact=email,
                    slot__starts_at__lte=joined,
                    slot__ends_at__gt=joined,
                    slot__zoom_join_url__contains=identifier,
                    gateway_verified_at__isnull=False,
                    status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED),
                )
                .select_related("slot")
            )
            matches = [booking for booking in candidates if meeting_id(booking.slot.zoom_join_url) == identifier]
            if len(matches) != 1:
                return Response(status=204)
            booking = matches[0]
            record, _ = TutorAcademicRecord.objects.get_or_create(
                booking=booking,
                defaults={"recorded_by": booking.slot.tutor},
            )
            if record.zoom_joined_at is None or joined < record.zoom_joined_at:
                record.zoom_joined_at = joined
            if not record.attendance:
                record.attendance = "attended"
            record.save(update_fields=["zoom_joined_at", "attendance", "updated_at"])
        return Response(status=204)
