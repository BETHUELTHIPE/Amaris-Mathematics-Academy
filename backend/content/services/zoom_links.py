"""Zoom links that tutors paste for their classes.

Tutors use their own Zoom accounts, so nothing here can ask Zoom whether a meeting exists.
These checks catch the mistakes that can be seen in the link itself.
"""

import re
from urllib.parse import parse_qs, urlsplit

from django.utils import timezone

from content.models import LiveClassBooking

NOT_A_ZOOM_LINK = (
    "This is not a Zoom link that a student can join with. In Zoom, open the meeting, "
    "choose Copy Invite Link and paste that link here."
)
HOST_LINK = (
    "This is your own host link, which would give the student control of your meeting. "
    "In Zoom, choose Copy Invite Link and paste that link here."
)
MEETING_PATH = re.compile(r"/[jw]/\d{9,11}/?")
PERSONAL_PATH = re.compile(r"/my/[A-Za-z0-9._-]+/?")


def is_zoom_host(host: str) -> bool:
    return host in ("zoom.us", "zoom.com") or host.endswith((".zoom.us", ".zoom.com"))


def zoom_link_problem(url: str) -> str:
    """Say in plain words why a student could not join with this link, or return an empty string."""
    try:
        parts = urlsplit(url)
        trusted = (
            parts.scheme == "https" and is_zoom_host(parts.hostname or "") and not parts.username and not parts.port
        )
    except ValueError:
        return NOT_A_ZOOM_LINK
    if not trusted:
        return NOT_A_ZOOM_LINK
    if parts.path.startswith("/s/") or "zak" in parse_qs(parts.query):
        return HOST_LINK
    if MEETING_PATH.fullmatch(parts.path) or PERSONAL_PATH.fullmatch(parts.path):
        return ""
    return NOT_A_ZOOM_LINK


def student_zoom_link(booking: LiveClassBooking) -> str:
    """The class link, only once this student's payment has been verified."""
    paid = booking.status == LiveClassBooking.Status.CONFIRMED and booking.gateway_verified_at
    return booking.slot.zoom_join_url if paid else ""


def can_change_zoom_link(booking: LiveClassBooking) -> bool:
    """A tutor may replace the link from accepting the booking until the class ends."""
    now = timezone.now()
    if booking.slot.ends_at <= now:
        return False
    if booking.status == LiveClassBooking.Status.PENDING_PAYMENT:
        return booking.hold_expires_at > now
    return booking.status == LiveClassBooking.Status.CONFIRMED
