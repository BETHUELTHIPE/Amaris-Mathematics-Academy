"""Record the Amaris AI Guide's explanations in George's voice.

Run it after changing the "spoken" text in frontend/lib/ai-guide-lessons.json. See README.md.
Only new or changed text is recorded.
"""

import hashlib
import json
from pathlib import Path

import speaker

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
AUDIO = FRONTEND / "public" / "ai-guide"
RECORDINGS = FRONTEND / "lib" / "ai-guide-recordings.json"


def main():
    lessons = json.loads((FRONTEND / "lib" / "ai-guide-lessons.json").read_text(encoding="utf-8"))
    old = json.loads(RECORDINGS.read_text(encoding="utf-8"))
    known = old["recordings"] if old["voice"] == speaker.VOICE else {}
    AUDIO.mkdir(parents=True, exist_ok=True)
    recordings = {}
    for lesson in lessons:
        name, text = lesson["id"], lesson["spoken"]
        path = AUDIO / f"{name}.mp3"
        recordings[name] = hashlib.sha256(text.encode()).hexdigest()
        if known.get(name) == recordings[name] and path.exists():
            continue
        path.write_bytes(speaker.speak(text, speaker.FULL_MODEL))
        print(f"Recorded {name}: {path.stat().st_size} bytes")
    for path in AUDIO.glob("*.mp3"):
        if path.stem not in recordings:
            path.unlink()
    RECORDINGS.write_text(
        json.dumps({"voice": speaker.VOICE, "recordings": recordings}, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
