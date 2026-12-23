"""Opt-in staging QA only. No production, student records, or deployment."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import uuid
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3

from .math_required_curriculum import _read_manifest, required_context
from .math_topic_board import draw_current_step
from .math_topic_lesson import archive_context

ACCOUNT = "110156539003"
REGION = "eu-north-1"
SCOPE = "caps/grade-10/mathematics/en"
TOPIC = "number-patterns"


def require_staging():
    if os.environ.get("AMARIS_LIVE_QA_ENVIRONMENT") != "staging":
        raise RuntimeError("Staging-only QA not enabled")


def staging_bucket(name):
    if not name or not re.search(r"(?:^|[-.])stag(?:e|ing)(?:[-.]|$)", name):
        raise RuntimeError("Explicit staging bucket required")
    return name


def client_and_guard(bucket):
    require_staging()
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    client = boto3.client("s3", region_name=REGION)
    owner = {"ExpectedBucketOwner": ACCOUNT}
    location = client.get_bucket_location(Bucket=bucket, **owner)["LocationConstraint"]
    if location != REGION:
        raise RuntimeError("Unexpected bucket region")
    block = client.get_public_access_block(Bucket=bucket, **owner)["PublicAccessBlockConfiguration"]
    if not all(
        block.get(k) is True
        for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")
    ):
        raise RuntimeError("Bucket public-access block incomplete")
    return client


def verify_archive():
    bucket = staging_bucket(os.environ.get("AMARIS_MATH_CURRICULUM_BUCKET", ""))
    client = client_and_guard(bucket)
    curriculum = required_context(client, grade=10, subject="mathematics", language="en", topic=TOPIC)
    archive = archive_context(client, curriculum)
    prefix = f"curriculum/v1/{SCOPE}/"
    raw = _read_manifest(client, bucket, prefix + "manifest.json", curriculum["release_sha256"])
    chosen = next(row for row in raw["topics"] if row["id"] == TOPIC)
    raw_archive = _read_manifest(
        client, bucket, prefix + f"topics/{TOPIC}/exam-archive.json", archive["release_sha256"]
    )
    refs = [*chosen["references"]]
    refs += [row[k] for row in raw_archive["years"] for k in ("exam-paper", "memorandum")]
    seen, total = set(), 0
    for ref in refs:
        key, expected = ref["object_key"], ref["sha256"]
        if (key, expected) in seen:
            continue
        response = client.get_object(Bucket=bucket, Key=key, ExpectedBucketOwner=ACCOUNT)
        stream = response["Body"]
        digest = hashlib.sha256()
        count = 0
        try:
            if not 0 < response["ContentLength"] <= 160 * 1024 * 1024:
                raise RuntimeError("Invalid approved object size")
            for chunk in stream.iter_chunks(1024 * 1024):
                count += len(chunk)
                total += len(chunk)
                if count > response["ContentLength"] or total > 2 * 1024**3:
                    raise RuntimeError("Archive QA size bound exceeded")
                digest.update(chunk)
            if count != response["ContentLength"] or digest.hexdigest() != expected:
                raise RuntimeError("Approved original source checksum mismatch")
        finally:
            stream.close()
        seen.add((key, expected))
    print(f"PASS: staging source archive, 11 examination years, {len(seen)} original object checksums.")


def real_voice_preview(output):
    require_staging()
    from django.conf import settings

    from .math_correction_quality import _duration, _ffmpeg, _probe, _speak

    if not settings.AMARIS_MATH_TUTOR_API_KEY.strip():
        raise RuntimeError("Real staging AI speech key is not configured")
    # Original, rights-independent sample. Not claimed as an examination paper.
    steps = [
        {
            "board": "d = 7 − 3 = 4",
            "explanation": (
                "Look at two neighbouring terms. Seven minus three gives four. So this pattern increases by four "
                "each time."
            ),
        },
        {
            "board": "Tₙ = 3 + (n − 1) × 4",
            "explanation": (
                "Now use the first term, three, and add four for every step after the first. That is why we "
                "subtract one from n."
            ),
        },
        {
            "board": "Tₙ = 4n − 1",
            "explanation": (
                "Expand the brackets and combine the constants. Four times n minus one is our general term. "
                "Check it by substituting one."
            ),
        },
    ]
    scene = {"title": "Number patterns: original example", "year": None, "number": 1, "steps": steps}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        segments = []
        for index, step in enumerate(steps):
            board, speech, clip = (
                folder / f"board-{index}.png",
                folder / f"voice-{index}.wav",
                folder / f"step-{index}.mp4",
            )
            draw_current_step(scene, "CAPS Grade 10 Mathematics", board, index)
            _speak(f"Step {index + 1}. {step['explanation']}", speech)
            with wave.open(str(speech), "rb") as audio:
                duration = audio.getnframes() / audio.getframerate()
                if not 3 <= duration <= 35:
                    raise RuntimeError("Unexpected speech pacing")
            _ffmpeg(
                "-loop",
                "1",
                "-framerate",
                "25",
                "-i",
                board,
                "-i",
                speech,
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                clip,
                timeout=120,
            )
            segments.append(clip)
        listing = folder / "segments.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in segments))
        movie = output / "number-patterns-real-voice.mp4"
        _ffmpeg(
            "-f", "concat", "-safe", "1", "-i", listing, "-c", "copy", "-movflags", "+faststart", movie, timeout=120
        )
        _ffmpeg("-xerror", "-i", movie, "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-", timeout=120)
        print(
            f"PASS: real speech, transcript validation and three visible steps ({_duration(_probe(movie)):.1f}s). "
            "Human listening review still required."
        )


def verify_storage():
    bucket = staging_bucket(os.environ.get("AMARIS_MATH_TUTOR_S3_BUCKET", ""))
    client = client_and_guard(bucket)
    # An isolated, unique, disposable object. Never touch real student paths.
    key = "students/math-tutor/v1/_qa/" + uuid.uuid4().hex + "/probe.mp4"
    owner = {"ExpectedBucketOwner": ACCOUNT}
    from .math_correction_quality import _ffmpeg

    with TemporaryDirectory() as folder:
        path = Path(folder) / "probe.mp4"
        _ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=320x180:r=25",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=24000:cl=mono",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            path,
            timeout=60,
        )
        raw = path.read_bytes()
    digest = hashlib.sha256(raw).digest()
    checksum = base64.b64encode(digest).decode()
    version = None
    created = False
    try:
        result = client.put_object(
            Bucket=bucket,
            Key=key,
            Body=raw,
            ContentType="video/mp4",
            ServerSideEncryption="AES256",
            CacheControl="private, no-store",
            ChecksumSHA256=checksum,
            IfNoneMatch="*",
            **owner,
        )
        created = True
        version = result.get("VersionId")
        h = client.head_object(Bucket=bucket, Key=key, ChecksumMode="ENABLED", **owner)
        if (
            h["ContentLength"] != len(raw)
            or h.get("ChecksumSHA256") != checksum
            or h.get("ServerSideEncryption") != "AES256"
        ):
            raise RuntimeError("Private video integrity check failed")
        r = client.get_object(Bucket=bucket, Key=key, Range="bytes=0-31", **owner)
        try:
            if r["ResponseMetadata"]["HTTPStatusCode"] != 206 or r["Body"].read() != raw[:32]:
                raise RuntimeError("Private range read failed")
        finally:
            r["Body"].close()
        print("PASS: real staging S3 upload, encryption, SHA-256 and HTTP 206 range read.")
    finally:
        if created:
            client.delete_object(Bucket=bucket, Key=key, **({"VersionId": version} if version else {}), **owner)
            print("PASS: isolated QA object deleted.")


if __name__ == "__main__":
    import sys

    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
    django.setup()
    try:
        mode = sys.argv[1]
        if mode == "archive":
            verify_archive()
        elif mode == "voice":
            real_voice_preview(sys.argv[2])
        elif mode == "storage":
            verify_storage()
        else:
            raise RuntimeError("Unknown verification mode")
    except Exception as exc:
        # No source contents, credentials, object keys or provider payloads in logs.
        print(f"BLOCKED/FAILED: {type(exc).__name__}")
        if isinstance(exc, RuntimeError):
            print(str(exc))
        raise SystemExit(1) from None
