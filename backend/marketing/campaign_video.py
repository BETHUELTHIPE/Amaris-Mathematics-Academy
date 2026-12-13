"""Render a short captioned pitch, using local tools and no external AI calls."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
)
WIDTH, HEIGHT = 540, 960
PHONE = "071 415 6665"


def _run(*args):
    return subprocess.run(args, check=True, capture_output=True, timeout=80).stdout


def _duration(path):
    return float(_run("ffprobe", "-v", "error", "-show_entries", "format=duration",
                      "-of", "default=nk=1:nw=1", str(path)))


def _draw(path, caption, number, total):
    image = Image.new("RGB", (WIDTH, HEIGHT), "#0d203c")
    draw = ImageDraw.Draw(image)
    font = next((path for path in FONTS if Path(path).is_file()), None)
    if not font:
        raise RuntimeError("DejaVu Sans is missing from the campaign task image.")
    header, body, small = (ImageFont.truetype(font, size) for size in (22, 32, 18))
    draw.rectangle((0, 0, WIDTH, 14), fill="#52e1c4")
    draw.text((36, 65), "AMARIS MATHEMATICS ACADEMY", font=header, fill="#52e1c4")
    draw.rounded_rectangle((22, 170, 518, 780), 24, fill="#172e50")
    lines, line = [], ""
    for word in caption.split():
        new = f"{line} {word}".strip()
        if draw.textlength(new, font=body) > 426:
            if not line or draw.textlength(word, font=body) > 426:
                raise ValueError("Campaign caption contains an oversized word.")
            lines.append(line)
            line = word
        else:
            line = new
    lines.append(line)
    if len(lines) > 11:
        raise ValueError("Campaign caption exceeds the screen.")
    y = 475 - len(lines) * 23
    for line in lines:
        draw.text((56, y), line, font=body, fill="#f8fafc")
        y += 46
    draw.text((36, 833), f"Amaris Admin: {PHONE}", font=small, fill="#f8fafc")
    draw.text((36, 872), "Synthetic narration · Captions on screen", font=small, fill="#a8bfdc")
    draw.rectangle((36, 924, 504, 929), fill="#29496b")
    draw.rectangle((36, 924, 36 + round(468 * number / total), 929), fill="#52e1c4")
    image.save(path)


def render(storyboard):
    # Do not put staff-entered text in an FFmpeg filter expression or shell.
    close = f"Use the Register page on the Amaris website, or call Amaris Admin at {PHONE}."
    captions = [scene[2] for scene in storyboard[:3]] + [close]
    with tempfile.TemporaryDirectory(prefix="amaris-campaign-") as folder:
        root = Path(folder)
        sections = []
        for index, text in enumerate(captions):
            txt, wav, png, mp4 = (root / f"scene{index}.{suffix}" for suffix in ("txt", "wav", "png", "mp4"))
            txt.write_text(text, encoding="utf-8")
            if shutil.which("espeak-ng"):
                _run("espeak-ng", "-v", "en-gb", "-s", "155", "-f", str(txt), "-w", str(wav))
            else:
                _run("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                     f"flite=textfile={txt}:voice=slt", "-ar", "44100", str(wav))
            secs = _duration(wav) + 0.4
            if index == 0 and secs > 4.0:
                raise ValueError("Shorten the opening hook.")
            if index == 3:
                secs = max(secs, 30.1 - sum(duration for _, duration in sections))
            _draw(png, text, index + 1, len(captions))
            _run("ffmpeg", "-nostdin", "-v", "error", "-loop", "1", "-i", str(png),
                 "-i", str(wav), "-af", "apad", "-t", f"{secs:.3f}", "-r", "24", "-pix_fmt", "yuv420p",
                 "-c:v", "libx264", "-preset", "veryfast", "-threads", "2", "-c:a", "aac", "-ar", "44100", str(mp4))
            sections.append((mp4, secs))
        listing = root / "concat.txt"
        listing.write_text("".join(f"file {file.name}\n" for file, _ in sections), encoding="ascii")
        output = root / "campaign.mp4"
        _run("ffmpeg", "-nostdin", "-v", "error", "-f", "concat", "-safe", "1", "-i", str(listing),
             "-c", "copy", "-movflags", "+faststart", str(output))
        streams = json.loads(_run("ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)))["streams"]
        if not (30 <= _duration(output) <= 60
                and any(s.get("codec_name") == "h264" and (s["width"], s["height"]) == (WIDTH, HEIGHT) for s in streams)
                and any(s.get("codec_name") == "aac" for s in streams)):
            raise ValueError("Video did not meet campaign media requirements.")
        _run("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-")
        if output.stat().st_size > 10 * 1024 * 1024:
            raise ValueError("Campaign video exceeds 10 MiB.")
        return output.read_bytes()
