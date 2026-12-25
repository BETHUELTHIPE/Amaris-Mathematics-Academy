"""Stop password guessing on the admin sign-in page.

After too many wrong passwords from one address, further tries from there are refused for a while, even
with the right password. Counting by address keeps an attacker from locking a real admin out.
"""

import json
import logging

from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.cache import cache

LIMIT = 10
PERIOD = 15 * 60
logger = logging.getLogger("amaris.security")


def client_address(request):
    """The gateway sends the visitor's address last. Anything before it could be made up."""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1].strip()
    return forwarded or request.META.get("REMOTE_ADDR", "")


class AmarisAdminSignInForm(AdminAuthenticationForm):
    def clean(self):
        key = f"admin-sign-in-failures:{client_address(self.request)}"
        failures = cache.get(key, 0)
        if failures >= LIMIT:
            self.report("admin_sign_in_blocked")
            raise forms.ValidationError(
                "Too many wrong sign-in attempts. Please wait 15 minutes, then try again.", code="too_many"
            )
        try:
            cleaned = super().clean()
        except forms.ValidationError:
            # Each wrong try starts the wait again.
            cache.set(key, failures + 1, PERIOD)
            self.report("admin_sign_in_failed")
            raise
        if self.get_user():  # an empty form passes too, and must not clear the count
            cache.set(key, 0, PERIOD)  # delete() would fail, and block the sign-in, while the cache is down
        return cleaned

    @staticmethod
    def report(event):
        # Counted by scripts/watch. No name or address, because this log must not hold personal details.
        logger.warning(json.dumps({"level": "WARNING", "event": event}))
