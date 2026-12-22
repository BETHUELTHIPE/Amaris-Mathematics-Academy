"""Reviewable, unsent AI Tutor notices using the official Amaris letterhead."""

from urllib.parse import urlsplit

from django.core.validators import validate_email

from content.services.official_letterhead import official_letterhead_email


def draft_notice(*, kind, audience, recipient, app_origin, authenticated_report_path, site):
    """Return one draft; caller must resolve a verified recipient at delivery.

    The route must enforce current dashboard ownership/authorization server-side.
    This module is intentionally not wired to SMTP or to Airflow.
    """
    validate_email(recipient)
    origin = urlsplit(app_origin)
    if (
        origin.scheme != "https"
        or not origin.hostname
        or origin.path not in ("", "/")
        or (origin.username is not None or origin.password is not None or origin.query or origin.fragment)
    ):
        raise ValueError("Official report links require the Academy HTTPS origin.")
    route = urlsplit(authenticated_report_path)
    if (
        not authenticated_report_path.startswith("/")
        or authenticated_report_path.startswith("//")
        or any(item in authenticated_report_path for item in ("\\", "%", "\r", "\n", "\t", ".."))
        or route.netloc
        or route.scheme
        or route.query
        or route.fragment
    ):
        raise ValueError("Report route must be a clean, local sign-in link.")
    if (audience, kind) not in {
        ("admin", "progress"),
        ("guardian", "progress"),
        ("student", "support"),
        ("guardian", "support"),
        ("admin", "support"),
    }:
        raise ValueError("Unsupported AI Tutor report audience.")
    support = kind == "support"
    heading = "Extra support with mathematics" if support else "Your Amaris mathematics progress update"
    intro = (
        "Extra practice can help. Sign in to see what to practise next. "
        "A live Zoom lesson with an Amaris tutor is optional if more guidance would help."
        if support
        else "A new progress report is ready. Sign in to review completed activities and marks."
    )
    if audience == "admin":
        heading = "AI Tutor learning support review" if support else "Fortnightly AI Tutor activity report"
        intro = (
            "A learner may benefit from extra support. Review the evidence before any outreach."
            if support
            else "The latest two-week summary of completed student activities and marks is ready."
        )
    return official_letterhead_email(
        subject=heading,
        heading=heading,
        body_lines=[intro, f"Sign in: {app_origin.rstrip('/')}{authenticated_report_path}"],
        to=[recipient],
        site=site,
    )
