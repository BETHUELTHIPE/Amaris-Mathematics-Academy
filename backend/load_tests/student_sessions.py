"""Signs the staging test account in several times, so load is spread over real sessions."""

from __future__ import annotations

import base64
import json
import logging
from urllib.parse import urlparse
from urllib.request import Request, urlopen

LOGGER = logging.getLogger(__name__)

# The size at which the website's sign-in library splits its cookie (@supabase/ssr).
MAX_COOKIE_SIZE = 3180


def cookie_header(auth_url: str, session: dict[str, object]) -> str:
    """The Cookie header a browser would send for this sign-in."""
    project = (urlparse(auth_url).hostname or "").split(".")[0]
    name = f"sb-{project}-auth-token"
    value = "base64-" + base64.urlsafe_b64encode(json.dumps(session).encode()).decode().rstrip("=")
    if len(value) <= MAX_COOKIE_SIZE:
        return f"{name}={value}"
    parts = [value[start : start + MAX_COOKIE_SIZE] for start in range(0, len(value), MAX_COOKIE_SIZE)]
    return "; ".join(f"{name}.{number}={part}" for number, part in enumerate(parts))


class StudentSessions:
    def __init__(self, auth_url: str, publishable_key: str, email: str, password: str) -> None:
        if urlparse(auth_url).scheme != "https":
            raise ValueError("The sign-in address must start with https.")
        if not (publishable_key and email and password):
            raise ValueError("The signed_in profile requires the staging test account and publishable key.")
        self.auth_url = auth_url.rstrip("/")
        self.publishable_key = publishable_key
        self.email = email
        self.password = password
        self.tokens: list[str] = []
        self.cookies: list[str] = []

    def _post(self, path: str, body: dict[str, str], token: str = "") -> bytes:
        headers = {"apikey": self.publishable_key, "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = Request(self.auth_url + path, data=json.dumps(body).encode(), headers=headers, method="POST")
        with urlopen(request, timeout=20) as response:
            return response.read()

    def open(self, count: int) -> None:
        for _ in range(count):
            session = json.loads(
                self._post("/auth/v1/token?grant_type=password", {"email": self.email, "password": self.password})
            )
            self.tokens.append(session["access_token"])
            self.cookies.append(cookie_header(self.auth_url, session))

    def close(self) -> None:
        """End only the sessions opened here; other sign-ins of the account stay."""
        failed = 0
        while self.tokens:
            try:
                self._post("/auth/v1/logout?scope=local", {}, self.tokens.pop())
            except OSError:
                failed += 1
        if failed:
            LOGGER.warning("%s of the test sign-ins could not be ended.", failed)
