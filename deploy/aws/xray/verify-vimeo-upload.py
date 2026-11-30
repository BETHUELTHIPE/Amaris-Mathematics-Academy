"""Exercise Amaris' Vimeo upload against the configured staging account."""

import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
django.setup()

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError

from content.services.course_media import (
    FOLDER,
    _NoRedirect,
    _vimeo,
    begin_video_upload,
    verify_video_upload,
)


def main(path):
    token = settings.ACADEMY_VIMEO_TOKEN
    if not token:
        raise SystemExit("BLOCKED: ACADEMY_VIMEO_TOKEN is missing from GitHub staging.")

    try:
        identity = _vimeo("/me?fields=uri")
    except HTTPError as error:
        raise SystemExit(f"BLOCKED: Vimeo identity check returned HTTP {error.code}. No upload attempted.") from None
    if identity.get("uri") != "/users/261260024":
        raise SystemExit("BLOCKED: this token is not authenticated to the academy Vimeo account.")
    try:
        folder = _vimeo(FOLDER + "?fields=uri")
    except HTTPError as error:
        raise SystemExit(f"BLOCKED: Vimeo folder check returned HTTP {error.code}. No upload attempted.") from None
    if folder.get("uri") != FOLDER:
        raise SystemExit("BLOCKED: could not verify the academy Vimeo folder.")
    print("PASS: authenticated Vimeo account and exact academy folder.", flush=True)

    domains = settings.ACADEMY_VIMEO_EMBED_DOMAINS
    if not domains:
        raise SystemExit("BLOCKED: set ACADEMY_VIMEO_EMBED_DOMAINS in GitHub staging. No upload attempted.")
    if any(not re.fullmatch(r"[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?)+", d) for d in domains):
        raise SystemExit("BLOCKED: provide HTTPS hostnames without a scheme, port or path.")

    opener = build_opener(_NoRedirect())
    staging_sha = os.environ["BACKEND_SHA"]
    verified_domains = []
    for domain in domains:
        try:
            with opener.open(f"https://{domain}/health/version/", timeout=8) as response:
                if json.loads(response.read(4096)).get("git_sha") == staging_sha:
                    verified_domains.append(domain)
        except (OSError, ValueError):
            continue
    if not verified_domains:
        raise SystemExit("BLOCKED: none of the embed hostnames served the pinned AWS staging release.")

    body = Path(path).read_bytes()
    if not 0 < len(body) <= 512_000:
        raise SystemExit("The synthetic fixture exceeds the upload test size limit.")
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    title = f"Amaris staging upload check {run}-{attempt}"
    user_id = "vimeo-staging-" + run
    print(f"Synthetic private video title: {title}", flush=True)
    stage = "creating the private upload"
    try:
        upload = begin_video_upload(
            user_id=user_id, asset_id="", provider="vimeo", filename="staging-check.mp4",
            size=len(body), title=title, scope="tutor",
        )
        claims = signing.loads(upload["ticket"], salt="academy-video-upload")
        print(f"Created private synthetic Vimeo video ID {claims['ref']}.", flush=True)
        url = upload["url"]
        parsed = urlsplit(url)
        if parsed.port not in (None, 443):
            raise ValueError("Unexpected upload service port.")
        stage = "transferring the synthetic MP4"
        headers = {"Tus-Resumable": "1.0.0", "Origin": f"https://{verified_domains[0]}"}
        with opener.open(Request(url, headers=headers, method="HEAD"), timeout=12) as response:
            if response.headers.get("Upload-Offset") != "0":
                raise ValueError("The new upload does not start at byte zero.")
        mid = len(body) // 2
        for start, end in ((0, mid), (mid, len(body))):
            request = Request(url, data=body[start:end], headers={
                **headers, "Upload-Offset": str(start), "Content-Type": "application/offset+octet-stream",
            }, method="PATCH")
            with opener.open(request, timeout=20) as response:
                if response.status != 204 or response.headers.get("Upload-Offset") != str(end):
                    raise ValueError("Vimeo did not acknowledge the expected byte offset.")
        print("PASS: Vimeo acknowledged both resumable chunks and the full byte count.", flush=True)

        stage = "verifying completion, folder and privacy"
        for attempt_no in range(12):
            try:
                reference, returned_title = verify_video_upload(
                    upload["ticket"], user_id=user_id, asset_id="", provider="vimeo", scope="tutor",
                )
                if reference != claims["ref"] or returned_title != title:
                    raise ValueError("The verified ticket does not match the synthetic video.")
                print("PASS: the Django verifier confirmed the upload, folder, restricted embeds and disabled downloads.")
                return
            except ValidationError:
                if attempt_no == 11:
                    raise
                time.sleep(5)
    except HTTPError as error:
        raise SystemExit(f"BLOCKED while {stage}: Vimeo returned HTTP {error.code}.") from None
    except (OSError, ValueError, ValidationError) as error:
        raise SystemExit(f"BLOCKED while {stage}: {type(error).__name__}.") from None


if __name__ == "__main__":
    main(sys.argv[1])
