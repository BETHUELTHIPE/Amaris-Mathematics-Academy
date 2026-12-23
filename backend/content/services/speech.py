"""Speak a saved Amaris Assistant answer with a natural Amazon Polly voice.

The browser's own voice stays the backup, so every failure here only changes how the answer sounds.
"""

import logging
import re

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.cache import caches
from django.utils import timezone
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

# Amazon Polly accepts at most 3,000 billed characters in one request.
MAX_CHARACTERS = 3000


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


def _reserve(characters: int) -> None:
    """Count characters against one daily limit for the whole site, so the monthly bill has a ceiling."""
    quota = caches["math_tutor_quota"]
    key = f"assistant-voice:{timezone.now():%Y%m%d}"
    try:
        quota.add(key, 0, timeout=2 * 24 * 60 * 60)
        used = quota.incr(key, characters)
    except (RedisError, OSError, ValueError) as exc:
        logger.warning("Assistant voice limit unavailable: %s", type(exc).__name__)
        raise SpeechUnavailable from exc
    if used > settings.AMARIS_ASSISTANT_VOICE_DAILY_CHARACTERS:
        logger.warning("Assistant voice daily limit reached")
        raise SpeechUnavailable


def speak(answer: str) -> bytes:
    """Return the answer as MP3 audio."""
    text = spoken_text(answer)
    if not settings.AMARIS_ASSISTANT_VOICE_ENABLED or not text or len(text) > MAX_CHARACTERS:
        raise SpeechUnavailable
    _reserve(len(text))
    try:
        polly = boto3.client(
            "polly",
            region_name=settings.AMARIS_ASSISTANT_VOICE_REGION,
            # The website stops waiting after 20 seconds, and the browser voice is the second attempt.
            config=Config(connect_timeout=3, read_timeout=12, retries={"total_max_attempts": 1}),
        )
        result = polly.synthesize_speech(
            Engine="generative",
            LanguageCode="en-ZA",
            VoiceId=settings.AMARIS_ASSISTANT_VOICE,
            OutputFormat="mp3",
            Text=text,
        )
        with result["AudioStream"] as stream:
            audio = stream.read()
    except (BotoCoreError, ClientError, OSError) as exc:
        # Never log the answer: it belongs to one visitor.
        code = exc.response.get("Error", {}).get("Code", "") if isinstance(exc, ClientError) else ""
        logger.warning("Assistant voice failure: %s %s", type(exc).__name__, code)
        raise SpeechUnavailable from exc
    if not audio:
        raise SpeechUnavailable
    return audio
