"""The fastest Claude model, for the website assistant, student support and enquiry replies.

Callers keep OpenAI as the backup.
"""

import logging

import anthropic
from django.conf import settings

logger = logging.getLogger(__name__)

# Claude's thinking counts towards this limit, so it is larger than a short written answer needs.
MAX_TOKENS = 2000


class ClaudeDeclined(RuntimeError):
    """Claude declined the request, so it must not be passed to another model."""


def claude_key() -> str:
    key = settings.AMARIS_ASSISTANT_ANTHROPIC_API_KEY.strip()
    if any(character.isspace() for character in key):
        logger.warning("Claude configuration rejected: key_contains_whitespace")
        return ""
    return key


def ai_configured() -> bool:
    return bool(claude_key() or getattr(settings, "OPENAI_API_KEY", ""))


def ask_claude(
    *, instructions: str, input_text: str, shared_text: str = "", timeout: float | None = None
) -> tuple[str, str] | None:
    """Return Claude's answer and its message id, or None when the backup should answer."""
    api_key = claude_key()
    if not api_key:
        return None
    content: list[anthropic.types.TextBlockParam] = [{"type": "text", "text": input_text}]
    if shared_text:
        # This text is the same for every visitor, so caching it makes answers faster.
        content.insert(0, {"type": "text", "text": shared_text, "cache_control": {"type": "ephemeral"}})
    try:
        # No retries: a visitor is waiting, and the backup is the second attempt.
        with anthropic.Anthropic(
            api_key=api_key, timeout=timeout or settings.AMARIS_ASSISTANT_CLAUDE_TIMEOUT_SECONDS, max_retries=0
        ) as client:
            message = client.messages.create(
                model=settings.AMARIS_ASSISTANT_CLAUDE_MODEL,
                max_tokens=MAX_TOKENS,
                system=instructions,
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": content}],
            )
    except anthropic.APIStatusError as exc:
        # Never log provider messages, visitor text or credentials.
        logger.warning("Claude HTTP failure: status=%s", exc.status_code)
        return None
    except anthropic.AnthropicError as exc:
        logger.warning("Claude failure: %s", type(exc).__name__)
        return None
    if message.stop_reason == "refusal":
        logger.warning("Claude declined a request")
        raise ClaudeDeclined("Claude declined the request.")
    answer = "".join(block.text for block in message.content if block.type == "text").strip()
    if message.stop_reason != "end_turn" or not answer:
        logger.warning("Claude answer was incomplete: %s", message.stop_reason)
        return None
    return answer, message.id[:120]
