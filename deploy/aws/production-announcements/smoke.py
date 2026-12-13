#!/usr/bin/env python3
"""Production announcements canary. Read-only, HTTPS verified, no cookies or secrets."""
import argparse
import ipaddress
import json
import re
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def validated_origin(url):
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None, 443):
        raise ValueError("A verified HTTPS production hostname is required")
    if p.path not in ("", "/") or p.query or p.fragment or "staging" in p.hostname or "localhost" in p.hostname:
        raise ValueError("Supply the production origin without a path")
    try:
        ipaddress.ip_address(p.hostname)
    except ValueError:
        return f"https://{p.hostname}"
    raise ValueError("Do not use a bare IP for production")


def request(url, headers=None):
    opener = build_opener(NoRedirect())
    try:
        response = opener.open(Request(url, headers=headers or {}), timeout=10)
    except HTTPError as e:
        response = e
    with response:
        return response.status, response.headers, response.read(1_048_577)


def check(origin, draft_id, public_ids, media_bucket):
    status, headers, body = request(origin + "/api/v1/announcements/", {"Accept": "application/json"})
    if status != 200 or "application/json" not in headers.get("Content-Type", "") or len(body) > 1_048_576:
        raise ValueError("The feed must return a bounded JSON response")
    rows = json.loads(body)
    if not isinstance(rows, list) or any(not isinstance(r, dict) or not isinstance(r.get("title"), str) for r in rows):
        raise ValueError("The public list contract was not met")
    ids = {media.get("id") for row in rows for media in (row.get("media") or []) if isinstance(media, dict)}
    if draft_id in ids:
        raise ValueError("The unpublished fixture is present in the feed")
    if not set(public_ids).issubset(ids):
        raise ValueError("A published canary is missing from the feed")
    # Do not follow redirects to login or any other host.
    for path in ("/admin/", "/api/v1/students/", f"/api/v1/marketing-media/{draft_id}/"):
        status, _, _ = request(origin + path)
        if status not in (403, 404):
            raise ValueError("A non-public route returned a response other than denial")
    for media_id in public_ids:
        status, headers, _ = request(origin + f"/api/v1/marketing-media/{media_id}/")
        dest = urlsplit(headers.get("Location", ""))
        if (status not in (302, 303, 307) or dest.scheme != "https" or dest.username or dest.password
                or dest.hostname != f"{media_bucket}.s3.eu-north-1.amazonaws.com"
                or "X-Amz-Signature" not in parse_qs(dest.query)
                or "no-store" not in headers.get("Cache-Control", "").lower()):
            raise ValueError("The media redirect is not a non-cacheable link to the approved private bucket")
        ranged, _, data = request(dest.geturl(), {"Range": "bytes=0-63"})
        if ranged != 206 or len(data) != 64:
            raise ValueError("Byte-range playback check did not pass")
        unsigned, _, _ = request(dest._replace(query="", fragment="").geturl())
        if unsigned not in (403, 404):
            raise ValueError("Direct access to the bucket object was not denied")
    return len(rows)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("origin")
    cli.add_argument("--draft-asset-id", type=int, required=True, help="Known unpublished production canary ID")
    cli.add_argument("--public-asset-id", type=int, action="append", default=[], help="Known published canary ID; repeat for each asset")
    cli.add_argument("--media-bucket", help="Exact approved Stockholm production bucket")
    args = cli.parse_args()
    if args.draft_asset_id <= 0 or any(item <= 0 for item in args.public_asset_id) or args.draft_asset_id in args.public_asset_id:
        cli.error("Canary IDs must be positive and distinct from the draft")
    if args.public_asset_id and (
        not args.media_bucket or not re.fullmatch("[a-z0-9-]{3,63}", args.media_bucket) or
        "stage" in args.media_bucket or "staging" in args.media_bucket
    ):
        cli.error("Pass the approved, non-staging production S3 bucket name")
    try:
        count = check(validated_origin(args.origin), args.draft_asset_id, args.public_asset_id, args.media_bucket)
    except ValueError as exc:
        cli.exit(1, f"Feed acceptance failed: {exc}\n")
    except Exception as exc:
        # Never print request URLs here: one may be a short-lived signed S3 URL.
        cli.exit(1, f"Feed acceptance failed ({type(exc).__name__})\n")
    print(f"Production feed checks passed: {count} notices, draft denied, {len(args.public_asset_id)} ranged media checks")


if __name__ == "__main__":
    main()
