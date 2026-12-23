"""Claude, the AI Tutor's main model. OpenAI stays in place as the backup.

The Tutor's callers build one request in the OpenAI Responses format. This
module sends that same request to Claude and hands the answer back in the
Responses format, so every caller validates both models' answers the same way.
"""

from __future__ import annotations

import json
import logging

import anthropic
from django.conf import settings

logger = logging.getLogger(__name__)

# Claude's thinking counts towards its output limit, so it needs more room than
# the limit the callers set for the written answer alone.
OUTPUT_ROOM = 2


class ClaudeDeclined(Exception):
    """Claude declined the request, so it must not be passed to another model."""


def claude_key():
    key = settings.AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY.strip()
    return "" if any(c.isspace() for c in key) else key


def claude_model(*, expert):
    return settings.AMARIS_MATH_TUTOR_CLAUDE_EXPERT_MODEL if expert else settings.AMARIS_MATH_TUTOR_CLAUDE_MODEL


def _block(part):
    if part["type"] == "input_text":
        return {"type": "text", "text": part["text"]}
    kind, field = {"input_image": ("image", "image_url"), "input_file": ("document", "file_data")}[part["type"]]
    media_type, data = part[field].removeprefix("data:").split(";base64,", 1)
    return {"type": kind, "source": {"type": "base64", "media_type": media_type, "data": data}}


def claude_request(payload, *, expert):
    """Turn one Responses request into a Messages request."""
    system = [{"type": "text", "text": payload["instructions"]}]
    messages = []
    for row in payload["input"]:
        blocks = [_block(part) for part in row["content"]]
        if row["role"] == "developer":
            system.extend(blocks)
        else:
            messages.append({"role": "user", "content": blocks})
    return {
        "model": claude_model(expert=expert),
        "max_tokens": payload["max_output_tokens"] * OUTPUT_ROOM,
        "system": system,
        "messages": messages,
        "output_config": {
            "effort": "medium",
            "format": {"type": "json_schema", "schema": payload["text"]["format"]["schema"]},
        },
        # If a safety check stops an ordinary maths question by mistake, another
        # Claude model answers it within the same request.
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",
    }


def claude_answer(payload, *, expert, maximum, timeout):
    """Return Claude's answer as Responses JSON, or None when the backup should answer."""
    request = claude_request(payload, expert=expert)
    try:
        # No retries: a student is waiting, and the backup is the second attempt.
        with anthropic.Anthropic(api_key=claude_key(), timeout=timeout, max_retries=0) as client:
            message = client.beta.messages.create(**request)
    except anthropic.APIStatusError as exc:
        # Do not log student work, answers, provider messages, or keys.
        logger.warning("Claude did not answer the math tutor (status %s)", exc.status_code)
        return None
    except anthropic.AnthropicError as exc:
        logger.warning("Claude did not answer the math tutor (%s)", type(exc).__name__)
        return None
    if message.stop_reason == "refusal":
        logger.warning("Claude declined a math tutor request")
        raise ClaudeDeclined
    texts = [block.text for block in message.content if block.type == "text"]
    if message.stop_reason != "end_turn" or not texts:
        logger.warning("Claude's math tutor answer was incomplete (%s)", message.stop_reason)
        return None
    body = json.dumps(
        {
            "status": "completed",
            "model": message.model,
            "output": [{"type": "message", "content": [{"type": "output_text", "text": texts[-1]}]}],
        }
    ).encode()
    if len(body) > maximum:
        logger.warning("Claude's math tutor answer was too long")
        return None
    return body
