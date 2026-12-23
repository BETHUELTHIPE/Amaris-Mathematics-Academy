"""Speak a saved Amaris Assistant answer in the Amaris voice, which runs beside the website (see voice/README.md).

The browser's own voice stays the backup, so every failure here only changes how the answer sounds.
"""

import json
import logging
import re
from http.client import HTTPException
from urllib.request import Request, urlopen

from django.conf import settings

logger = logging.getLogger(__name__)

# Speech starts after the first part is ready, and each part is made while the one before it plays.
PART_CHARACTERS = 120
MAX_PART_CHARACTERS = 1000
# The website stops waiting after 20 seconds.
TIMEOUT_SECONDS = 18


class SpeechUnavailable(RuntimeError):
    """The answer cannot be spoken now, so the browser voice should read it."""


def spoken_text(answer: str) -> str:
    """Write an answer the way a person would say it. The visible answer does not change."""
    text = re.sub(r"https?://\S+", "the link on your screen", answer)
    text = re.sub(r"(?<![\w/])/([a-z][a-z-]*)(?:/[\w-]+)*/?", lambda m: f"the {m[1].replace('-', ' ')} page", text)
    # An amount in rand is written before the number but said after it.
    text = re.sub(r"\bR ?(\d+(?:[ ,]\d{3})*)(?:\.00)?(?![\d.]*\d)", lambda m: re.sub("[ ,]", "", m[1]) + " rand", text)
    text = re.sub(r"[*_`#]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def spoken_parts(answer: str) -> list[str]:
    """Split an answer between sentences into parts that are quick to speak."""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", spoken_text(answer)):
        if parts and len(parts[-1]) + len(sentence) < PART_CHARACTERS:
            parts[-1] += f" {sentence}"
        elif sentence:
            parts.append(sentence)
    return parts


def speak(text: str) -> bytes:
    """Return one part as MP3 audio."""
    if not settings.AMARIS_ASSISTANT_VOICE_URL or len(text) > MAX_PART_CHARACTERS:
        raise SpeechUnavailable
    request = Request(
        f"{settings.AMARIS_ASSISTANT_VOICE_URL}/speak",
        data=json.dumps({"text": text}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310  # Address set by the operator.
            audio = response.read()
    except (OSError, HTTPException) as exc:
        # Never log the answer: it belongs to one visitor.
        logger.warning("Assistant voice failure: %s %s", type(exc).__name__, getattr(exc, "code", ""))
        raise SpeechUnavailable from exc
    if not audio:
        raise SpeechUnavailable
    return audio
