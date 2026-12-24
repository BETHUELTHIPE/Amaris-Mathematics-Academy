"""The few Zoom calls the academy needs, through a Server-to-Server OAuth app in its own account."""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings

TOKEN_URL = "https://zoom.us/oauth/token"
API = "https://api.zoom.us/v2"


class ZoomError(Exception):
    """A message that is safe to show to the academy's administrators."""


class _HttpsRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ZoomError("Zoom sent an unsafe download address.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _is_zoom(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    host = parsed.hostname or ""
    return parsed.scheme == "https" and (host == "zoom.us" or host.endswith(".zoom.us"))


def meeting_id(url: str) -> str | None:
    if not _is_zoom(url):
        return None
    match = re.fullmatch(r"/j/(\d{9,11})/?", urlsplit(url).path)
    return match.group(1) if match else None


class ZoomClient:
    """Use one client for one job: its access token lasts an hour."""

    def __init__(self) -> None:
        pair = f"{settings.ZOOM_API_CLIENT_ID}:{settings.ZOOM_API_CLIENT_SECRET}".encode()
        request = Request(
            TOKEN_URL,
            data=urlencode({"grant_type": "account_credentials", "account_id": settings.ZOOM_API_ACCOUNT_ID}).encode(),
            headers={"Authorization": f"Basic {base64.b64encode(pair).decode()}"},
        )
        self._token = self._json(request).get("access_token", "")
        if not self._token:
            raise ZoomError("Zoom did not accept the academy's connection details.")

    def _json(self, request: Request) -> dict[str, Any]:
        try:
            with build_opener(_HttpsRedirects()).open(request, timeout=15) as response:
                body = response.read(8 * 1024 * 1024)
            return json.loads(body) if body else {}
        except HTTPError as exc:
            if exc.code == 404:
                raise ZoomError("This Zoom meeting is not in the academy's Zoom account.") from exc
            raise ZoomError(f"Zoom refused the request (error {exc.code}).") from exc
        except (OSError, ValueError) as exc:
            raise ZoomError("Zoom could not be reached.") from exc

    def _call(self, method: str, path: str, data: dict | None = None) -> dict[str, Any]:
        request = Request(
            API + path,
            method=method,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json"},
        )
        request.add_unredirected_header("Authorization", f"Bearer {self._token}")
        return self._json(request)

    def set_recording(self, meeting: str, on: bool) -> str:
        """Set automatic cloud recording and return the meeting host's Zoom ID."""
        host = str(self._call("GET", f"/meetings/{meeting}").get("host_id") or "")
        self._call("PATCH", f"/meetings/{meeting}", {"settings": {"auto_recording": "cloud" if on else "none"}})
        return host

    def recordings(self, host: str, start, end) -> list[dict[str, Any]]:
        query = urlencode({"from": f"{start:%Y-%m-%d}", "to": f"{end:%Y-%m-%d}", "page_size": 300})
        return self._call("GET", f"/users/{quote(host, safe='')}/recordings?{query}").get("meetings") or []

    def trash_recording(self, meeting_uuid: str) -> None:
        """Move Zoom's copy to its trash, where Zoom keeps it for a while before deleting it."""
        # Zoom asks for IDs that contain a slash to be encoded twice.
        encoded = quote(quote(meeting_uuid, safe=""), safe="")
        self._call("DELETE", f"/meetings/{encoded}/recordings?action=trash")

    def open_download(self, url: str):
        if not _is_zoom(url):
            raise ZoomError("Zoom sent an unsafe download address.")
        request = Request(url)
        # Not repeated on redirects, so the token never leaves Zoom.
        request.add_unredirected_header("Authorization", f"Bearer {self._token}")
        try:
            response = build_opener(_HttpsRedirects()).open(request, timeout=60)
        except OSError as exc:
            raise ZoomError("Zoom would not start the download.") from exc
        if "html" in response.headers.get("Content-Type", ""):
            response.close()
            raise ZoomError("Zoom asked for a sign-in instead of sending the video.")
        return response
