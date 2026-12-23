"""Private full-topic rendering; rejects incorrect timing or overflowing boards."""

from __future__ import annotations

import hashlib
import math
import wave
from pathlib import Path

from PIL import Image

from .math_correction_quality import _duration, _ffmpeg, _probe, _speak, render_available
from .math_topic_board import HEIGHT, WIDTH, draw_current_step
from .math_topic_lesson import (
    AUDIO_RATE,
    LESSON_SECONDS,
    SCENE_SECONDS,
    VIDEO_FPS,
    TopicLessonRejected,
    step_slots,
    validate_story,
)


def render_topic(directory, story, curriculum, archive, *, speak=None):
    """Render a lesson at its natural pace, with a strict fifteen-minute ceiling.

    Uses transcript-checked speech from the existing trusted renderer.
    Each board displays only the currently narrated step, followed by a reading pause.
    """
    if not render_available():
        raise TopicLessonRejected("Renderer unavailable")
    scenes = validate_story(story, curriculum, archive)
    speak = speak or _speak
    level = curriculum["scope"].split("/")[1]
    level_title = (
        level.replace("-", " ").title() if level.startswith("grade-") else f"NC(V) Level {level.rsplit('-', 1)[1]}"
    )
    topic_title = f'{level_title} · {curriculum["topic"]["title"]}'
    directory = Path(directory)
    listing: list[str] = []
    expected = []
    timeline_samples = 0
    audio_file = directory / "topic.wav"
    with wave.open(str(audio_file), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(AUDIO_RATE)
        for scene in scenes:
            number = scene["number"]
            clips, boards, sample_counts = [], [], []
            for step_index, step in enumerate(scene["steps"]):
                board = directory / f"board-{number:02d}-{step_index + 1}.png"
                draw_current_step(scene, topic_title, board, step_index)
                clip = directory / f"speech-{number:02d}-{step_index + 1}.wav"
                speak(f"Step {step_index + 1}. {step['explanation']}", clip)
                with wave.open(str(clip), "rb") as source:
                    if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, AUDIO_RATE):
                        raise TopicLessonRejected("Unexpected narration format")
                    count = source.getnframes()
                    if not 0 < count <= SCENE_SECONDS * AUDIO_RATE:
                        raise TopicLessonRejected("Unexpected narration length")
                    data = source.readframes(count)
                    if len(data) != count * 2:
                        raise TopicLessonRejected("Truncated narration")
                clips.append(data)
                boards.append(board)
                sample_counts.append(count)
            slots = step_slots(sample_counts, practice_pause=scene["kind"] == "practice-question")
            if timeline_samples + sum(slots) > LESSON_SECONDS * AUDIO_RATE:
                raise TopicLessonRejected("Lesson would exceed fifteen minutes")
            for board, data, count, slot in zip(boards, clips, sample_counts, slots, strict=True):
                audio.writeframes(data)
                audio.writeframes(bytes((slot - count) * 2))
                listing.extend((f"file '{board.name}'", f"duration {slot / AUDIO_RATE:.6f}"))
                # Verify each step during its actual spoken explanation.
                expected.append((board, (timeline_samples + count // 2) / AUDIO_RATE))
                timeline_samples += slot
    scheduled_seconds = timeline_samples / AUDIO_RATE
    if not 0 < scheduled_seconds <= LESSON_SECONDS:
        raise TopicLessonRejected("Unexpected lesson timeline")
    # concat demuxer needs the final still repeated to honor its last duration.
    listing.append(f"file '{expected[-1][0].name}'")
    concat = directory / "topic-boards.txt"
    concat.write_text("\n".join(listing) + "\n", encoding="utf-8")
    movie = directory / "topic.mp4"
    _ffmpeg(
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        concat,
        "-i",
        audio_file,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-vf",
        f"fps={VIDEO_FPS}",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "1",
        "-t",
        f"{scheduled_seconds:.6f}",
        "-movflags",
        "+faststart",
        movie,
        timeout=900,
    )
    media = _probe(movie)
    streams = media["streams"]
    measured = _duration(media)
    if (
        not math.isfinite(measured)
        or not 0 < measured <= LESSON_SECONDS
        or abs(measured - scheduled_seconds) > 0.05
        or len(streams) != 2
        or not any(s["codec_type"] == "audio" and s["codec_name"] == "aac" for s in streams)
        or not any(
            s["codec_type"] == "video" and s["codec_name"] == "h264" and (s["width"], s["height"]) == (WIDTH, HEIGHT)
            for s in streams
        )
    ):
        raise TopicLessonRejected("Invalid video duration or streams")
    _ffmpeg("-xerror", "-i", movie, "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-", timeout=600)
    from PIL import ImageChops, ImageStat

    for board, offset in expected:
        frame = directory / f"checked-{offset:.6f}.png"
        _ffmpeg("-ss", f"{offset:.6f}", "-i", movie, "-frames:v", "1", frame, timeout=20)
        with Image.open(board) as approved, Image.open(frame) as actual:
            if max(ImageStat.Stat(ImageChops.difference(approved.convert("RGB"), actual.convert("RGB"))).mean) > 5:
                raise TopicLessonRejected("Rendered board differs from validated board")
    with movie.open("rb") as binary:
        return movie, hashlib.file_digest(binary, "sha256").hexdigest(), round(measured * 1000)
