"""TEMPORARY: does the Tutor's Claude key work? Prints pass or the kind of failure, never the key."""
import os
import anthropic
key = os.environ.get("CLAUDE_KEY", "").strip()
print("KEY saved under AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY:", bool(key))
if key:
    client = anthropic.Anthropic(api_key=key, timeout=40, max_retries=1)
    for model in ("claude-sonnet-5-6", "claude-opus-5-6"):
        try:
            reply = client.messages.create(model=model, max_tokens=300, output_config={"effort": "low"},
                                           messages=[{"role": "user", "content": "Reply with OK."}])
            print("KEY", model, "pass", reply.stop_reason)
        except anthropic.APIStatusError as exc:
            print("KEY", model, "no credit" if "credit balance" in str(exc).lower() else f"rejected {exc.status_code}")
        except anthropic.APIConnectionError:
            print("KEY", model, "no connection")
