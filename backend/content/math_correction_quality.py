"""Trusted rendering for correction lessons; never publish a student's browser bytes."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

from .math_activity_bank import grade_items
from .math_activity_models import MathTutorActivity
from .math_activity_review import mark_on_hold
from .math_tutor_assets import MathTutorAsset

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
MAX_BYTES = 32 * 1024 * 1024
MAX_SCENE_SECONDS = 40
TITLE_CARD_SECONDS = 3
ACADEMY_NAME = "Amaris Mathematics Academy"
ACADEMY_LOGO = Path(__file__).with_name("brand") / "amaris-academy-icon-192.png"
SAST = ZoneInfo("Africa/Johannesburg")
WIDTH, HEIGHT = 1280, 720


class CorrectionRejected(ValueError):
    """The authoritative input is inconsistent, never try to make up a lesson."""


class ArtifactRejected(ValueError):
    """The render is corrupted, incomplete or differs from our canonical board."""


@dataclass(frozen=True)
class Scene:
    number: int
    question: str
    submitted: int
    answer: int
    steps: tuple[str, ...]

    @property
    def speech(self):
        return (
            f"Question {self.number}. {self.question} "
            f"I read your final answer as {self.submitted}. "
            f"{' '.join(self.steps)} The correct final answer is {self.answer}."
        )


@dataclass(frozen=True)
class LessonTitle:
    topic: str
    scheduled_local: str


def lesson_title(topic, created_at):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", topic) or len(topic) > 90 or created_at.utcoffset() is None:
        raise CorrectionRejected("invalid_title_details")
    local = created_at.astimezone(SAST)
    return LessonTitle(topic.replace("-", " ").capitalize(), f"{local:%d %B %Y}  •  {local:%H:%M} SAST")


def canonical_story(activity):
    """Bind the canonical correction to the source used for the actual mark."""
    if (
        activity.status != MathTutorActivity.Status.FINAL
        or not activity.corrections_at
        or not activity.submitted_at
        or not activity.marked_at
        or not activity.photo_id
        or activity.photo_id != activity.submitted_photo_id
        or mark_on_hold(activity)
    ):
        raise CorrectionRejected("not_marked_or_held")
    photo = activity.photo
    if (
        photo.student_id != activity.student_id
        or photo.kind != MathTutorAsset.Kind.SOURCE
        or photo.status != MathTutorAsset.Status.READY
        or not photo.mime.startswith("image/")
    ):
        raise CorrectionRejected("wrong_photo")
    from .math_exam_activity import verify_issued
    from .math_required_curriculum import CurriculumUnavailable
    from .math_tutor_vault import s3

    try:
        verify_issued(s3(), activity)
    except CurriculumUnavailable as exc:
        raise CorrectionRejected("corresponding_memorandum_unverified") from exc
    rows, readings = activity.rubric, activity.readings
    if not isinstance(rows, list) or not isinstance(readings, list) or not 1 <= len(rows) <= 5:
        raise CorrectionRejected("invalid_rubric")
    if activity.possible_marks != len(rows) or len(readings) != len(rows):
        raise CorrectionRejected("incomplete_marks")
    scenes = []
    for index, (row, submitted) in enumerate(zip(rows, readings, strict=True), 1):
        if (
            not isinstance(row, dict)
            or type(row.get("number")) is not int
            or row["number"] != index
            or type(row.get("answer")) is not int
            or type(submitted) is not int
            or abs(row["answer"]) > 1_000_000_000
            or abs(submitted) > 1_000_000_000
        ):
            raise CorrectionRejected("invalid_answer")
        question, steps = row.get("question"), row.get("steps")
        if (
            not isinstance(question, str)
            or not 1 <= len(question) <= 240
            or not question.strip()
            or not isinstance(steps, list)
            or not 1 <= len(steps) <= 3
            or not all(isinstance(step, str) and 1 <= len(step) <= 200 and step.strip() for step in steps)
        ):
            raise CorrectionRejected("invalid_instruction")
        if row["answer"] != submitted:
            scenes.append(Scene(index, question, submitted, row["answer"], tuple(steps)))
    if grade_items(rows, readings) != activity.earned_marks or not scenes:
        raise CorrectionRejected("inconsistent_or_no_mistakes")
    signed_source = {
        "version": 1,
        "activity": str(activity.pk),
        "student": str(activity.student_id),
        "source": str(photo.pk),
        "marked_at": activity.marked_at.isoformat(),
        "track": activity.track,
        "level": activity.level,
        "topic": activity.topic,
        "rubric": rows,
        "readings": readings,
    }
    digest = hashlib.sha256(
        json.dumps(signed_source, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return tuple(scenes), digest


def render_available():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe") and Path(FONT).is_file() and ACADEMY_LOGO.is_file())


def _run(args, timeout):
    result = subprocess.run(
        args, check=True, timeout=timeout, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    return result.stdout


def _ffmpeg(*args, timeout=35):
    return _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-filter_threads",
            "1",
            "-threads",
            "1",
            *map(str, args),
        ],
        timeout,
    )


def _probe(path):
    return json.loads(
        _run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name,codec_type,width,height:format=duration",
                "-of",
                "json",
                str(path),
            ],
            10,
        )
    )


def _duration(probe):
    try:
        seconds = float(probe["format"]["duration"])
    except (TypeError, ValueError, KeyError):
        raise ArtifactRejected("invalid_duration") from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise ArtifactRejected("invalid_duration")
    return seconds


def _title_card(title, path):
    card = Image.new("RGB", (WIDTH, HEIGHT), "#eef5ff")
    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle((50, 42, WIDTH - 50, HEIGHT - 42), radius=28, fill="white", outline="#c8d8ed", width=3)
    draw.rounded_rectangle((86, 86, 186, 186), radius=18, fill="#f1f6ff")
    try:
        with Image.open(ACADEMY_LOGO) as official:
            if official.format != "PNG" or official.size != (192, 192):
                raise ArtifactRejected("invalid_academy_logo")
            icon = official.convert("RGBA").resize((84, 84), Image.Resampling.LANCZOS)
            card.paste(icon, (94, 94), icon)
    except OSError:
        raise ArtifactRejected("invalid_academy_logo") from None
    draw.text((225, 100), ACADEMY_NAME, font=ImageFont.truetype(FONT, 47), fill="#102952")
    draw.text((227, 153), "VERIFIED CLASS ACTIVITY CORRECTION", font=ImageFont.truetype(FONT, 23), fill="#344e76")
    draw.line((90, 219, WIDTH - 90, 219), fill="#d4dfed", width=3)
    for size in range(76, 37, -2):
        topic_font = ImageFont.truetype(FONT, size)
        if draw.textlength(title.topic, font=topic_font) <= WIDTH - 190:
            break
    else:
        raise CorrectionRejected("title_card_overflow")
    draw.text((90, 290), title.topic, font=topic_font, fill="#102952")
    draw.text((95, 450), f"Requested  {title.scheduled_local}", font=ImageFont.truetype(FONT, 32), fill="#344e76")
    draw.text(
        (95, 610), "Amaris AI Tutor  ·  Private student lesson", font=ImageFont.truetype(FONT, 24), fill="#425672"
    )
    card.save(path, "PNG")


def _encode_board(board, audio, part):
    _ffmpeg(
        "-loop",
        "1",
        "-framerate",
        "12",
        "-i",
        board,
        "-i",
        audio,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "1",
        "-shortest",
        part,
    )
    return _duration(_probe(part))


def _whiteboard(scene, path, *, step_index):
    image = Image.new("RGB", (WIDTH, HEIGHT), "#f7fbff")
    draw = ImageDraw.Draw(image)
    title = ImageFont.truetype(FONT, 39)
    body = ImageFont.truetype(FONT, 27)
    draw.rectangle((0, 0, WIDTH, 107), fill="#102952")
    draw.text((62, 30), f"{ACADEMY_NAME}  •  Question {scene.number}", font=title, fill="white")
    draw.text((62, 675), "AI-generated narration • verified against the marked assignment", font=body, fill="#425672")
    y = 137
    if not 0 <= step_index <= len(scene.steps) + 1:
        raise CorrectionRejected("invalid_step")
    if step_index == 0:
        paragraphs = [(scene.question, "#132b51"), (f"Your answer as read: {scene.submitted}", "#69482a")]
    elif step_index <= len(scene.steps):
        paragraphs = [(f"Step {step_index}. {scene.steps[step_index - 1]}", "#132b51")]
    else:
        paragraphs = [(f"Correct answer: {scene.answer}", "#145535")]
    for value, colour in paragraphs:
        line = ""
        for word in value.split():
            combined = f"{line} {word}".strip()
            if draw.textlength(combined, font=body) > WIDTH - 124:
                if not line or y > HEIGHT - 82:
                    raise CorrectionRejected("board_overflow")
                draw.text((62, y), line, font=body, fill=colour)
                y += 34
                line = word
            else:
                line = combined
        if y > HEIGHT - 82 or draw.textlength(line, font=body) > WIDTH - 124:
            raise CorrectionRejected("board_overflow")
        draw.text((62, y), line, font=body, fill=colour)
        y += 54
    image.save(path, "PNG")


_SMALL = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_OPERATORS = {
    "−": " minus ",
    "-": " minus ",
    "–": " minus ",
    "×": " times ",
    "÷": " divided by ",
    "/": " over ",
    "+": " plus ",
    "=": " equals ",
    "%": " percent ",
    "²": " squared ",
    "±": " plus or minus ",
    "≠": " does not equal ",
    "^": " to the power of ",
    "(": " open bracket ",
    ")": " close bracket ",
}


def _int_words(value):
    if value < 20:
        return _SMALL[value]
    if value < 100:
        return _TENS[value // 10] + (" " + _SMALL[value % 10] if value % 10 else "")
    for scale, name in ((10**9, "billion"), (10**6, "million"), (1000, "thousand"), (100, "hundred")):
        if value >= scale:
            high, rest = divmod(value, scale)
            return _int_words(high) + " " + name + (" " + _int_words(rest) if rest else "")
    raise AssertionError("unreachable")


def _spell_math(value):
    # Preserve signs/operators; only remove punctuation that cannot change
    # the supported whole-number rubric. Unknown symbols are not ignored.
    value = re.sub(r"(?<=\d)[ ,](?=\d{3}(?!\d))", "", value)
    value = re.sub(r"(?<=\d)\.(?=\d)", " point ", value)
    value = re.sub(r"\bR(\d+)", r" \1 rand ", value)
    value = re.sub(r"(?<=\w)['’](?=\()", " prime ", value)
    value = re.sub(
        r"\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)-(?=[a-z])", r"\1 ", value, flags=re.IGNORECASE
    )
    value = re.sub(r"(?<=\d)(?=[a-zA-Z])|(?<=[a-zA-Z])(?=\d)", " ", value)
    value = re.sub(r"\d+", lambda m: _int_words(int(m[0])) if len(m[0]) <= 10 else m[0], value)
    value = value.translate(str.maketrans(_OPERATORS))
    return " ".join(value.split())


def _word_tokens(value):
    # Unlike a similarity score or a model's self-assessment, this does not
    # accept insertions/deletions, changed answers or dropped minus signs.
    return tuple(re.findall(r"\w+|[^\w\s.,!?;:\"']", _spell_math(value).casefold()))


def _speech_chunks(text):
    expanded = _spell_math(text)
    pieces = []
    current = ""
    for clause in re.split(r"(?<=[.!?])\s+", expanded):
        if len(clause) > 390:
            raise CorrectionRejected("narration_too_long")
        if current and len(current) + len(clause) + 1 > 380:
            pieces.append(current)
            current = clause
        else:
            current = f"{current} {clause}".strip()
    if current:
        pieces.append(current)
    if not 1 <= len(pieces) <= 3:
        raise CorrectionRejected("too_many_narration_segments")
    return pieces


def _speak(text, audio):
    import io

    from .math_tutor_realtime import realtime_narration

    with wave.open(str(audio), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        for segment in _speech_chunks(text):
            tokens = tuple(re.findall(r"\w+|[^\w\s.,!?;:\"']", segment.casefold()))
            clip = realtime_narration(
                key=settings.AMARIS_MATH_TUTOR_API_KEY,
                voice=settings.AMARIS_MATH_TUTOR_VOICE,
                text=segment,
                transcript_validator=lambda spoken, tokens=tokens: tokens == _word_tokens(spoken),
            )
            with wave.open(io.BytesIO(clip), "rb") as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 24000):
                    raise ArtifactRejected("wrong_audio_format")
                out.writeframes(wav.readframes(wav.getnframes()))


def render_canonical_video(directory, scenes, *, title):
    """Render the approved title card, boards and fixed script as two streams."""
    if not render_available():
        raise ArtifactRejected("renderer_unavailable")
    intro = directory / "title-card.png"
    silent = directory / "title-card.wav"
    intro_segment = directory / "title-card.mp4"
    _title_card(title, intro)
    with wave.open(str(silent), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(bytes(TITLE_CARD_SECONDS * 24000 * 2))
    intro_seconds = _encode_board(intro, silent, intro_segment)
    if abs(intro_seconds - TITLE_CARD_SECONDS) > 0.25:
        raise ArtifactRejected("invalid_title_duration")
    segments = [intro_segment]
    expected = [(intro, intro_seconds)]
    for index, scene in enumerate(scenes):
        # Only the current step is visible. Never show a final answer early.
        narration = [
            f"Let's look at question {scene.number}. {scene.question} I read your final answer as {scene.submitted}.",
            *(f"Step {step_index}. {step}" for step_index, step in enumerate(scene.steps, 1)),
            f"Therefore, the correct final answer is {scene.answer}.",
        ]
        for step_index, speech in enumerate(narration):
            board = directory / f"board-{index}-{step_index}.png"
            audio = directory / f"audio-{index}-{step_index}.wav"
            part = directory / f"scene-{index}-{step_index}.mp4"
            _whiteboard(scene, board, step_index=step_index)
            _speak(speech, audio)
            media = _probe(audio)
            length = _duration(media)
            if not 0.5 <= length <= MAX_SCENE_SECONDS or not any(s["codec_type"] == "audio" for s in media["streams"]):
                raise ArtifactRejected("invalid_narration")
            # A short silent thinking pause after each spoken step.
            with wave.open(str(audio), "rb") as original:
                params, pcm = original.getparams(), original.readframes(original.getnframes())
            with wave.open(str(audio), "wb") as paused:
                paused.setparams(params)
                paused.writeframes(pcm + bytes(params.framerate * params.sampwidth * params.nchannels))
            seconds = _encode_board(board, audio, part)
            if sum(t for _, t in expected) + seconds > 900:
                raise ArtifactRejected("lesson_exceeds_15_minutes")
            expected.append((board, seconds))
            segments.append(part)
    listing = directory / "segments.txt"
    listing.write_text("".join(f"file '{path.name}'\n" for path in segments), encoding="utf-8")
    movie = directory / "verified.mp4"
    _ffmpeg(
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        listing,
        "-c",
        "copy",
        "-map_metadata",
        "-1",
        "-metadata",
        f"title={title.topic}",
        "-metadata",
        f"artist={ACADEMY_NAME}",
        "-movflags",
        "+faststart",
        movie,
    )
    if _duration(_probe(movie)) > 900:
        raise ArtifactRejected("lesson_exceeds_15_minutes")
    return movie, expected


def verify_video(movie, expected):
    """Decode the rendered file, compare every board, and produce an artifact hash."""
    if not expected or not 8 <= movie.stat().st_size <= MAX_BYTES:
        raise ArtifactRejected("invalid_video_size")
    media = _probe(movie)
    length = _duration(media)
    if length > 900:
        raise ArtifactRejected("lesson_exceeds_15_minutes")
    streams = media["streams"]
    audio = [stream for stream in streams if stream["codec_type"] == "audio"]
    video = [stream for stream in streams if stream["codec_type"] == "video"]
    if (
        len(streams) != 2
        or len(audio) != 1
        or audio[0]["codec_name"] != "aac"
        or len(video) != 1
        or video[0]["codec_name"] != "h264"
        or (video[0]["width"], video[0]["height"]) != (WIDTH, HEIGHT)
        or abs(length - sum(seconds for _, seconds in expected)) > 1.0
    ):
        raise ArtifactRejected("video_does_not_match_story")
    # Decode both complete streams to catch truncated files, then compare the
    # rendered frame in the middle of each scene to its approved board.
    _ffmpeg("-xerror", "-i", movie, "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-", timeout=40)
    elapsed = 0.0
    for index, (board, seconds) in enumerate(expected):
        frame = movie.parent / f"verified-frame-{index}.png"
        _ffmpeg("-ss", f"{elapsed + 0.5 * seconds:.4f}", "-i", movie, "-frames:v", "1", frame, timeout=12)
        with Image.open(board) as approved, Image.open(frame) as decoded:
            a, b = approved.convert("RGB"), decoded.convert("RGB")
            difference = ImageStat.Stat(ImageChops.difference(a, b))
            if max(difference.mean) > 5.0:
                raise ArtifactRejected("frame_does_not_match_board")
        elapsed += seconds
    with movie.open("rb") as data:
        binary = hashlib.file_digest(data, "sha256").digest()
    return binary.hex(), base64.b64encode(binary).decode("ascii")
