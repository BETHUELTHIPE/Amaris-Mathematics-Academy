"""Amaris email letterhead. Keep this module dependency-free for AWS Lambda."""

from html import escape
from urllib.parse import urlsplit

ACADEMY = "Amaris Mathematics Academy"
CONTACT = "071 415 6665 · bethuelmoukangwe8@gmail.com"
ADDRESS = "27 Tshivhase Street, Atteridgeville, Pretoria, 0008"
LOGO = (
    "https://raw.githubusercontent.com/BETHUELTHIPE/Amaris-Mathematics-Academy/"
    "e1bdde2ef46b5a2f6b9834c6ccf526d04ab35ff3/frontend/public/brand/amaris-academy-icon-192.png"
)


def letterhead_text(body):
    return f"{ACADEMY}\n{CONTACT}\n{ADDRESS}\n\n{body}"


def letterhead_html(heading, body, *, action_url="", action_label="Open Amaris"):
    link = ""
    if action_url:
        try:
            url = urlsplit(action_url)
            valid = (
                url.scheme == "https"
                and url.hostname
                and not url.username
                and not url.password
                and not any(ord(c) < 33 for c in action_url)
            )
        except ValueError:
            valid = False
        if valid:
            link = (
                f'<p><a style="color:#1f5bbd" href="{escape(action_url, quote=True)}">'
                f"{escape(action_label)}</a></p>"
            )
    paragraphs = "".join(
        f'<p style="margin:0 0 14px;overflow-wrap:anywhere">{escape(line)}</p>'
        for line in body.splitlines()
        if line.strip()
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"></head>'
        '<body style="background:#f5f7fb;color:#263852;font-family:Arial,sans-serif;margin:0;padding:20px">'
        '<table role="presentation" style="width:100%;max-width:640px;margin:auto;background:#fff;'
        'border:1px solid #dce4ef;border-top:6px solid #ffcc66"><tr><td style="padding:24px">'
        f'<img src="{LOGO}" alt="{ACADEMY} logo" width="60" height="60">'
        f'<p style="font-size:22px;color:#07152d;font-weight:bold;margin:10px 0">{ACADEMY}</p>'
        '<p style="color:#1f5bbd;font-size:12px">MATHEMATICS · LEARNING · PROGRESS</p>'
        f'<p style="font-size:12px">{CONTACT}<br>{ADDRESS}</p><hr style="border:0;border-top:1px solid #dce4ef">'
        f'<h1 style="font-size:22px;color:#07152d">{escape(heading)}</h1>'
        f"{paragraphs}{link}</td></tr></table></body></html>"
    )
