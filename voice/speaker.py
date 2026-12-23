"""George, the Amaris voice: the open-source Kokoro model, run on our own server."""

import io
import os
import re
from functools import cache

VOICE = "bm_george"
SPEED = 0.95
# On ARM servers this smaller version of the model speaks about three times faster than the full one.
FAST_MODEL = "kokoro-v1.0.int8.onnx"
FULL_MODEL = "kokoro-v1.0.onnx"
# The model reads these as words ("eeb", "awz") unless the letters are written apart.
LETTERS = ("AWS", "EFT", "FAQ", "IEB", "OTP", "USSD")


def pronounce(text: str) -> str:
    """Rewrite only what the model would say wrongly."""
    text = re.sub(rf"\b({'|'.join(LETTERS)})(?=s?\b)", lambda m: "-".join(m[1]), text)
    # Say a South African phone number digit by digit.
    return re.sub(
        r"(?<![\d+])(0\d\d)[ -]?(\d{3})[ -]?(\d{4})(?!\d)",
        lambda m: ", ".join(" ".join(part) for part in m.groups()),
        text,
    )


@cache
def _model(name: str):
    import onnxruntime
    from kokoro_onnx import Kokoro

    # Send no usage reports to the runtime's makers.
    onnxruntime.disable_telemetry_events()
    folder = os.environ.get("KOKORO_MODEL_DIR", "/models")
    options = onnxruntime.SessionOptions()
    # The website shares this server, so leave it some processor time.
    options.intra_op_num_threads = int(os.environ.get("VOICE_THREADS", "2"))
    session = onnxruntime.InferenceSession(f"{folder}/{name}", options, providers=["CPUExecutionProvider"])
    return Kokoro.from_session(session, f"{folder}/voices-v1.0.bin")


def speak(text: str, model: str = FAST_MODEL) -> bytes:
    """Return the text spoken as MP3."""
    import soundfile

    samples, rate = _model(model).create(pronounce(text), voice=VOICE, speed=SPEED, lang="en-gb")
    # The model can go slightly over full volume, which would crackle.
    samples = samples * (0.8 / max(abs(samples).max(), 1e-6))
    audio = io.BytesIO()
    soundfile.write(audio, samples, rate, format="MP3")
    return audio.getvalue()
