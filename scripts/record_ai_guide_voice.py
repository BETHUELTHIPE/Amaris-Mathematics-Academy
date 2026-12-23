"""Record the Amaris AI Guide's explanations with Amazon Polly.

Run it after changing the "spoken" text in frontend/lib/ai-guide-lessons.json, with AWS credentials
that allow polly:SynthesizeSpeech. Only new or changed text is recorded. All ten cost about 6 US cents.
"""

import hashlib
import json
from pathlib import Path

import boto3

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
AUDIO = FRONTEND / "public" / "ai-guide"
RECORDINGS = FRONTEND / "lib" / "ai-guide-recordings.json"
VOICE = "Ayanda"
# The South African voice is not offered in the Stockholm region.
REGION = "eu-central-1"


def main():
    lessons = json.loads((FRONTEND / "lib" / "ai-guide-lessons.json").read_text(encoding="utf-8"))
    old = json.loads(RECORDINGS.read_text(encoding="utf-8"))
    known = old["recordings"] if old["voice"] == VOICE else {}
    polly = boto3.client("polly", region_name=REGION)
    AUDIO.mkdir(parents=True, exist_ok=True)
    recordings = {}
    for lesson in lessons:
        name, text = lesson["id"], lesson["spoken"]
        path = AUDIO / f"{name}.mp3"
        recordings[name] = hashlib.sha256(text.encode()).hexdigest()
        if known.get(name) == recordings[name] and path.exists():
            continue
        result = polly.synthesize_speech(
            Engine="generative", LanguageCode="en-ZA", VoiceId=VOICE, OutputFormat="mp3", Text=text
        )
        with result["AudioStream"] as stream:
            path.write_bytes(stream.read())
        print(f"Recorded {name}: {len(text)} characters, {path.stat().st_size} bytes")
    for path in AUDIO.glob("*.mp3"):
        if path.stem not in recordings:
            path.unlink()
    RECORDINGS.write_text(json.dumps({"voice": VOICE, "recordings": recordings}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
