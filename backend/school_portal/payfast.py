"""School invoices use the existing sandbox verifier; never a live checkout toggle."""

import ipaddress
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from content.services.payfast_security import (
    PAYFAST_SANDBOX_PROCESS_URL,
    PAYFAST_SANDBOX_VALIDATE_URL,
    PayFastSandboxConfig,
    PayFastSandboxVerifier,
    build_sandbox_checkout_fields,
)

from .billing import record_payfast
from .models import SchoolInvoice


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _config():
    values = settings.SCHOOLS_PAYFAST_SANDBOX
    origin = settings.SCHOOLS_PORTAL_ORIGIN
    parsed = urlsplit(origin)
    if (
        not settings.SCHOOLS_PORTAL_ENABLED
        or not values["enabled"]
        or settings.SCHOOLS_DEPLOYMENT_ENV != "staging"
        or not all(values[k] for k in ("merchant_id", "merchant_key", "passphrase"))
        or parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        return None
    destination = origin.rstrip("/") + reverse("school_portal:home")
    return PayFastSandboxConfig(
        values["merchant_id"],
        values["merchant_key"],
        values["passphrase"],
        destination,
        destination,
        origin.rstrip("/") + reverse("school_portal:payfast-itn"),
    )


def checkout(invoice):
    config = _config()
    if not config or invoice.paid_at:
        return None
    return {
        "action": PAYFAST_SANDBOX_PROCESS_URL,
        "fields": build_sandbox_checkout_fields(
            {
                "m_payment_id": str(invoice.pk),
                "amount": format(invoice.total, ".2f"),
                "item_name": "Amaris school invoice",
                "custom_str1": "amaris-school-v1",
                "custom_str2": str(invoice.school_id),
            },
            config=config,
        ),
    }


def _provider_validate(payload):
    request = Request(
        PAYFAST_SANDBOX_VALIDATE_URL,
        data=urlencode([(k, v) for k, v in payload.items() if k != "signature"]).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=6) as reply:
            return reply.status == 200 and reply.read(32).strip() == b"VALID"
    except OSError:
        return False


def _peer(request):
    source = request.META.get("REMOTE_ADDR", "")
    trusted = settings.SCHOOLS_PAYFAST_SANDBOX["trusted_proxies"]
    try:
        if any(ipaddress.ip_address(source) in ipaddress.ip_network(n, strict=False) for n in trusted):
            chain = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")
            if len(chain) > 12:
                return ""
            # The managed proxy must append its observed socket peer.
            source = chain[-1].strip()
        return str(ipaddress.ip_address(source))
    except ValueError:
        return ""


@csrf_exempt
@require_POST
def itn(request):
    config = _config()
    if not config:
        raise Http404
    allowed = settings.SCHOOLS_PAYFAST_SANDBOX["sources"]
    source = _peer(request)
    if not source or not allowed:
        return HttpResponse(status=403)
    if request.content_type != "application/x-www-form-urlencoded":
        return HttpResponse(status=400)
    if int(request.META.get("CONTENT_LENGTH") or 0) > 16384:
        return HttpResponse(status=400)
    if any(len(v) != 1 for _, v in request.POST.lists()):
        return HttpResponse(status=400)
    payload = dict(request.POST.items())

    def verify(data):
        verifier = PayFastSandboxVerifier(
            merchant_id=config.merchant_id,
            passphrase=config.passphrase,
            source_ip=source,
            allowed_sources=allowed,
            valid_data_checker=_provider_validate,
        )
        if not verifier.verify_notification(data):
            return False
        school = SchoolInvoice.objects.filter(pk=data.get("m_payment_id")).values_list("school_id", flat=True).first()
        return school is not None and str(school) == data.get("custom_str2")

    try:
        record_payfast(payload=payload, verify=verify)
    except (ValidationError, SchoolInvoice.DoesNotExist, ValueError):
        return HttpResponse(status=400)
    return HttpResponse(status=200)
