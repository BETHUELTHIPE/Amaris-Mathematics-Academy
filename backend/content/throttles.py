"""Limits for visitors who are not signed in."""

import ipaddress

from rest_framework.permissions import SAFE_METHODS
from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle


def from_our_website(request):
    """The website's own server beside this one asks for pages on behalf of every visitor in the country.

    The gateway always adds a visitor's address, so a request from this machine without one is ours.
    """
    if request.META.get("HTTP_X_FORWARDED_FOR"):
        return False
    try:
        return ipaddress.ip_address(request.META.get("REMOTE_ADDR", "")).is_loopback
    except ValueError:
        return False


class PublicReadThrottle(AnonRateThrottle):
    """Published information, such as announcements, class times and the list of schools."""

    scope = "public_read"

    def get_cache_key(self, request, view):
        return None if from_our_website(request) else super().get_cache_key(request, view)


class VisitorThrottle(AnonRateThrottle):
    """The usual limit: strict for sending things, and wide for reading."""

    def __init__(self):
        self.reading = PublicReadThrottle()
        super().__init__()

    def allow_request(self, request, view):
        if request.method in SAFE_METHODS:
            return self.reading.allow_request(request, view)
        return super().allow_request(request, view)

    def wait(self):
        return self.reading.wait() if hasattr(self.reading, "history") else super().wait()


class EnquirySenderThrottle(SimpleRateThrottle):
    """At most five enquiries an hour from one email address, whatever network it comes from."""

    scope = "enquiries_per_email"

    def get_cache_key(self, request, view):
        email = str(request.data.get("email") or "").strip().lower() if hasattr(request.data, "get") else ""
        return self.cache_format % {"scope": self.scope, "ident": email[:254]} if email else None
