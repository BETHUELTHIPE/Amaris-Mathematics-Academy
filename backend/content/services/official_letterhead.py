"""Existing Amaris letterhead, adapted for formal HTML email communications.

Matches the frontend BrandLetterhead / BrandDocumentFooter: academy logo,
name, tagline, approved CMS contact information, address, website, gold accent
and a document reference. Never interpolate untrusted content without escaping.
"""

from __future__ import annotations

import re
from html import escape
from urllib.parse import urlsplit

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from content.models import SiteSettings
from content.services.zoom_links import zoom_link_problem

ACADEMY_LOGO_URL = (
    "https://raw.githubusercontent.com/BETHUELTHIPE/Amaris-Mathematics-Academy/"
    "e1bdde2ef46b5a2f6b9834c6ccf526d04ab35ff3/frontend/public/brand/amaris-academy-icon-192.png"
)


def _branding(site: SiteSettings | None) -> SiteSettings:
    return site if site is not None else SiteSettings.objects.first() or SiteSettings()


def _safe_site_url() -> str:
    """Return the configured public https origin, or an empty string when none is valid."""
    site_url = str(getattr(settings, "PUBLIC_SITE_URL", "") or "").rstrip("/")
    try:
        parts = urlsplit(site_url)
    except ValueError:
        return ""
    return (
        site_url
        if parts.scheme == "https"
        and parts.hostname
        and not (parts.username or parts.password or parts.query or parts.fragment)
        else ""
    )


def _line_html(line: str, site_url: str) -> str:
    """Escape one line, making links to Zoom and to our own website clickable."""

    def part(text: str) -> str:
        shown = escape(text, quote=True)
        ours = bool(site_url) and text.startswith(f"{site_url}/")
        if text.startswith("https://") and (ours or not zoom_link_problem(text)):
            return f'<a href="{shown}" style="color:#1f5bbd;font-weight:bold">{shown}</a>'
        return shown

    return "".join(part(text) for text in re.split(r"(https://\S+)", line))


def official_letterhead_html(
    *,
    heading: str,
    body_lines: list[str],
    reference: str = "",
    site: SiteSettings | None = None,
) -> str:
    """Render a legible, escaped formal email inside the existing letterhead."""

    site = _branding(site)
    name, email, phone, address = site.site_name, site.email, site.phone, site.address
    url = _safe_site_url()

    def e(value: object) -> str:
        return escape(str(value), quote=True)

    body = "".join(
        (
            f'<p style="margin:0 0 14px;line-height:1.7;overflow-wrap:anywhere">{_line_html(str(line), url)}</p>'
            if line
            else '<div style="height:8px"></div>'
        )
        for line in body_lines
    )
    logo_html = (
        f'<img src="{ACADEMY_LOGO_URL}" alt="{e(name)} logo" '
        'width="64" height="64" style="vertical-align:middle;display:inline-block;margin-right:16px">'
    )
    web_html = f"<br><strong>Web:</strong> {e(url)}" if url else ""
    reference_html = (
        f'<p style="font-size:12px;color:#60708a;margin-top:18px">Reference: {e(reference)}</p>' if reference else ""
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"></head>'
        '<body style="margin:0;padding:24px;background:#f5f7fb;color:#263852;font-family:Arial,Helvetica,sans-serif">'
        '<table role="presentation" cellpadding="0" cellspacing="0" style="max-width:660px;width:100%;margin:auto;'
        'background:#fff;border:1px solid #dce4ef;border-radius:16px;overflow:hidden">'
        '<tr><td style="height:7px;background:#ffcc66"></td></tr>'
        '<tr><td style="padding:22px 28px 14px">'
        f"{logo_html}"
        f'<span style="color:#07152d;font-size:22px;font-weight:bold;vertical-align:middle">{e(name)}</span>'
        '<div style="font-size:11px;letter-spacing:1px;color:#1f5bbd;margin-top:12px">'
        "MATHEMATICS · LEARNING · PROGRESS</div>"
        f'<div style="font-size:12px;color:#60708a;margin-top:8px">Managing Director: {e(site.managing_director)}</div>'
        "</td></tr>"
        '<tr><td style="padding:12px 28px;background:#f6f8fc;border-top:1px solid #dce4ef;'
        'border-bottom:1px solid #dce4ef;color:#43526a;font-size:12px;line-height:1.7">'
        f"<strong>Cell:</strong> {e(phone)} &nbsp; <strong>Email:</strong> {e(email)}<br>"
        f"<strong>Address:</strong> {e(address)}{web_html}"
        "</td></tr>"
        '<tr><td style="padding:28px">'
        f'<h1 style="font-size:22px;color:#07152d;margin:0 0 22px">{e(heading)}</h1>'
        f"{body}{reference_html}</td></tr>"
        '<tr><td style="padding:16px 28px;border-top:2px solid #ffcc66;color:#60708a;font-size:11px;line-height:1.7">'
        f"{e(name)} · {e(address)}<br>{e(phone)} · {e(email)}<br>"
        "Professional mathematics education and learner support</td></tr>"
        "</table></body></html>"
    )


def official_letterhead_email(
    *,
    subject: str,
    heading: str,
    body_lines: list[str],
    to: list[str],
    reference: str = "",
    site: SiteSettings | None = None,
    bcc: list[str] | None = None,
    reply_to: list[str] | None = None,
) -> EmailMultiAlternatives:
    """Prepare both email formats with identical company identity and content."""
    site = _branding(site)
    header = [
        site.site_name,
        "MATHEMATICS · LEARNING · PROGRESS",
        f"Managing Director: {site.managing_director}",
        f"Cell: {site.phone} | Email: {site.email}",
        f"Address: {site.address}",
    ]
    if url := _safe_site_url():
        header.append(f"Web: {url}")
    footer = ["", site.site_name, "Professional mathematics education and learner support"]
    if reference:
        footer.append(f"Reference: {reference}")
    message = EmailMultiAlternatives(
        subject=subject,
        body="\n".join([*header, "", heading, "", *body_lines, *footer]),
        to=to,
        bcc=bcc,
        reply_to=reply_to,
    )
    message.attach_alternative(
        official_letterhead_html(heading=heading, body_lines=body_lines, reference=reference, site=site),
        "text/html",
    )
    return message
