"""Move production Auth redirects to its verified AWS CloudFront origin."""

from __future__ import annotations

import argparse
import json
import os
import re
import runpy
import sys
from pathlib import Path
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

PROJECT = "epkcuseloinygkakxxdu"
ROOT = Path(__file__).resolve().parents[3]
CALLBACKS = ("/auth/confirm", "/auth/callback", "/reset-password/verify")
CLOUDFRONT = re.compile(r"https://[a-z0-9]+\.cloudfront\.net")


def allowlist(value: str | None) -> list[str]:
    return [url.strip() for url in (value or "").split(",") if url.strip()]


def render_url(value: str) -> bool:
    domain = (urlsplit(value).hostname or "").rstrip(".")
    return any(domain == suffix or domain.endswith("." + suffix) for suffix in ("render.com", "onrender.com"))


def redirect_changes(config: dict, origin: str | None) -> dict[str, str | None]:
    current = allowlist(config.get("uri_allow_list"))
    if origin is None:
        # Supabase accepts redirects on the Site URL host independently of the allowlist.
        # Remove only a redundant HTTPS entry on that exact origin before the AWS cutover.
        site = urlsplit(config.get("site_url") or "")
        remaining = []
        for entry in current:
            parsed = urlsplit(entry)
            redundant = (
                render_url(entry)
                and site.scheme == parsed.scheme == "https"
                and site.hostname == parsed.hostname
                and (site.port or 443) == (parsed.port or 443)
                and not (parsed.username or parsed.password)
            )
            if not redundant:
                remaining.append(entry)
        # The Management API supports null for an empty allowlist and may ignore an empty string.
        return {"uri_allow_list": ",".join(remaining) or None} if remaining != current else {}

    if not CLOUDFRONT.fullmatch(origin):
        raise ValueError("The production origin must be the verified HTTPS CloudFront hostname.")
    retained = [url for url in current if not render_url(url)]
    requested = dict.fromkeys([*retained, *(origin + path for path in CALLBACKS)])
    return {
        "site_url": origin,
        "uri_allow_list": ",".join(requested),
    }


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def get_route(url: str) -> tuple[int, str, bytes]:
    opener = build_opener(NoRedirect())
    try:
        response = opener.open(url, timeout=12)
    except HTTPError as exc:
        response = exc
    with response:
        return response.code, response.headers.get("Location", ""), response.read(2 * 1024 * 1024)


def verify_aws_routes(origin: str, get_route=get_route) -> None:
    if not CLOUDFRONT.fullmatch(origin):
        raise ValueError("The production origin must be the verified HTTPS CloudFront hostname.")
    status, _, health = get_route(origin + "/health/ready")
    if status != 200 or json.loads(health) != {"status": "ok", "service": "amaris-student-frontend"}:
        raise ValueError("The production Amaris frontend readiness check failed.")

    for path, marker in (
        ("/login", b"Sign in with a six-digit email code"),
        ("/reset-password/verify", b"Verify your password reset"),
    ):
        status, _, page = get_route(origin + path)
        if status != 200 or marker not in page:
            raise ValueError(f"The production {path} route did not serve the expected Amaris page.")

    for path in CALLBACKS[:2]:
        status, location, _ = get_route(origin + path)
        redirect = urlsplit(urljoin(origin, location))
        if (
            status not in (302, 303, 307, 308)
            or (redirect.scheme, redirect.netloc, redirect.path) != ("https", urlsplit(origin).netloc, "/login")
            or not redirect.query.startswith("error=")
        ):
            raise ValueError(f"The production {path} route did not reject an empty callback at the same origin.")


def field_matches(key, actual, expected) -> bool:
    if key == "uri_allow_list":
        return allowlist(actual) == allowlist(expected)
    return actual == expected


def update_redirects(request, token: str, origin: str | None, verify=verify_aws_routes) -> None:
    if origin is not None:
        verify(origin)
    before = request("GET", PROJECT, token)
    values = redirect_changes(before, origin)
    patch = {key: value for key, value in values.items() if not field_matches(key, before.get(key), value)}
    if not patch:
        print("PASS: no Auth redirect settings require this update.")
        print(f"Remaining Render allowlist entries: {sum(map(render_url, allowlist(before.get('uri_allow_list'))))}.")
        return

    expected = {"site_url": before.get("site_url"), "uri_allow_list": before.get("uri_allow_list")} | patch
    print(f"Explicit redirect entries before update: {len(allowlist(before.get('uri_allow_list')))}.")
    request("PATCH", PROJECT, token, patch)
    # A successful PATCH can take time to appear in later configuration reads.
    for delay in (0, 2, 4, 8, 15, 25, 30, 30):
        if delay:
            sleep(delay)
        after = request("GET", PROJECT, token)
        if all(field_matches(key, after.get(key), value) for key, value in expected.items()):
            print("PASS: production Auth redirect settings verified after update.")
            print(f"Remaining Render allowlist entries: {sum(map(render_url, allowlist(after.get('uri_allow_list'))))}.")
            return

    # Restore only our writes. A concurrent update to a different value belongs to its author.
    restore = {
        key: before[key]
        for key, value in patch.items()
        if field_matches(key, after.get(key), value) and before.get(key) is not None
    }
    if restore:
        request("PATCH", PROJECT, token, restore)
        after = request("GET", PROJECT, token)
    if all(field_matches(key, after.get(key), before.get(key)) for key in expected):
        raise RuntimeError("The new redirects could not be verified. The previous routes were verified after rollback.")
    raise RuntimeError("The redirect readback differed and requires production review.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("remove-redundant", "apply"))
    parser.add_argument("--origin")
    args = parser.parse_args()
    if (args.mode == "apply") != bool(args.origin):
        parser.error("--origin is required for apply and only apply")
    token = os.environ.get("SUPABASE_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("The protected production Auth Management credential is missing.")
    request = runpy.run_path(str(ROOT / "scripts/configure_supabase_auth_otp.py"))["request_config"]
    update_redirects(request, token, args.origin)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"BLOCK: {exc if type(exc) is RuntimeError else type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from None
