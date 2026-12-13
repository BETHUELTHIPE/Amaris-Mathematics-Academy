"""Single-step topic whiteboard: no previous or future equations are drawn."""
from PIL import Image, ImageDraw, ImageFont

from .math_topic_lesson import TopicLessonRejected

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
WIDTH, HEIGHT = 1280, 720


def draw_current_step(scene, topic, path, step_index):
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    draw = ImageDraw.Draw(image)
    header = ImageFont.truetype(FONT, 27)
    title = ImageFont.truetype(FONT, 37)
    draw.rectangle((0, 0, WIDTH, 100), fill="#102952")
    for y, text in ((13, "AMARIS MATHEMATICS ACADEMY"), (51, topic)):
        if draw.textlength(text, font=header) > WIDTH - 100:
            raise TopicLessonRejected("Topic heading overflow")
        draw.text((50, y), text, font=header, fill="white")
    label = scene["title"]
    if scene["year"] is not None:
        label = f"{scene['year']} | {label}"
    if draw.textlength(label, font=title) > WIDTH - 100:
        raise TopicLessonRejected("Whiteboard title overflow")
    draw.text((50, 135), label, font=title, fill="#102952")
    step = scene["steps"][step_index]
    draw.text((65, 230), f"Step {step_index + 1}", font=title, fill="#2563eb")
    equation_font = ImageFont.truetype(FONT, 46)
    if draw.textlength(step["board"], font=equation_font) > WIDTH - 130:
        raise TopicLessonRejected("Whiteboard equation overflow")
    draw.text((65, 335), step["board"], font=equation_font, fill="#172d48")
    draw.line((50, 635, WIDTH - 50, 635), fill="#cbd5e1", width=2)
    draw.text((50, 655), f"AI Tutor  |  {scene['number']:02d}/30", font=header, fill="#425672")
    image.save(path, "PNG")


