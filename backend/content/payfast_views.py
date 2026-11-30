from __future__ import annotations

import ipaddress
import os

from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import ErrorDetailSerializer, PayFastITNRequestSerializer, PayFastITNStatusSerializer
from .services.live_classes import process_live_class_notification
from .services.payments import HttpPayFastVerificationGateway, process_payfast_notification
from .services.video_requests import process_video_request_notification

DEFAULT_PAYFAST_NETWORKS = (
    "197.97.145.144/28",
    "41.74.179.192/27",
    "102.216.36.0/28",
    "102.216.36.128/28",
    "144.126.193.139/32",
)


def _allowed_networks():
    configured = os.getenv("PAYFAST_ALLOWED_NETWORKS", "").strip()
    values = (
        [item.strip() for item in configured.split(",") if item.strip()]
        if configured
        else list(DEFAULT_PAYFAST_NETWORKS)
    )
    return tuple(ipaddress.ip_network(value, strict=False) for value in values)


def _trusted_proxy_hops() -> int:
    """Number of trusted reverse proxies in front of this service (0 = not configured)."""
    try:
        return max(int(os.getenv("PAYFAST_TRUSTED_PROXY_HOPS", "0")), 0)
    except ValueError:
        return 0


def _request_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        entries = [entry.strip() for entry in forwarded.split(",") if entry.strip()]
        hops = _trusted_proxy_hops()
        if hops and entries:
            # Each trusted proxy appends the address it received the request from, so the
            # client address as seen by the outermost trusted proxy is `hops` entries from
            # the end. Anything earlier in the header is caller-controlled and ignored.
            return entries[max(len(entries) - hops, 0)]
        # Legacy behaviour (PAYFAST_TRUSTED_PROXY_HOPS unset): the first entry is
        # caller-controlled. Set PAYFAST_TRUSTED_PROXY_HOPS to harden the allowlist check.
        return entries[0] if entries else ""
    return str(request.META.get("REMOTE_ADDR", "")).strip()


class PayFastITNView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        request=PayFastITNRequestSerializer,
        responses={
            200: PayFastITNStatusSerializer,
            400: ErrorDetailSerializer,
            403: ErrorDetailSerializer,
            503: ErrorDetailSerializer,
        },
        auth=[],
    )
    def post(self, request):
        remote_ip = _request_ip(request)
        try:
            source = ipaddress.ip_address(remote_ip)
        except ValueError:
            return Response({"detail": "Invalid payment notification source."}, status=403)

        if not any(source in network for network in _allowed_networks()):
            return Response({"detail": "Payment notification source is not trusted."}, status=403)

        payload = {str(key): str(value) for key, value in request.data.items()}
        gateway = HttpPayFastVerificationGateway()
        local_reference = str(payload.get("m_payment_id", ""))
        if local_reference.startswith("LCB-"):
            result = process_live_class_notification(payload, gateway=gateway)
        elif local_reference.startswith("VRQ-"):
            result = process_video_request_notification(payload, gateway=gateway)
        else:
            result = process_payfast_notification(payload, gateway=gateway)
        if result.accepted:
            return Response({"status": result.payment_status}, status=200)
        if result.retryable:
            return Response({"detail": result.reason}, status=503)
        return Response({"detail": result.reason}, status=400)
