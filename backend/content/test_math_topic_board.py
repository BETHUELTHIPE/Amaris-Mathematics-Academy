import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

from .math_topic_board import draw_current_step
from .math_topic_lesson import TopicLessonRejected


class CurrentStepBoardTests(unittest.TestCase):
    def test_only_current_equation_and_step_number_are_drawn(self):
        scene = {
            "number": 1,
            "scene_count": 12,
            "title": "Find the general term",
            "year": 2025,
            "steps": [{"board": "d = 7 − 3 = 4"}, {"board": "Tₙ = 4n − 1"}],
        }
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            first, second = folder / "one.png", folder / "two.png"
            real_draw = ImageDraw.Draw
            captured = []

            def record_draw(image, *args, **kwargs):
                draw = real_draw(image, *args, **kwargs)
                original_text = draw.text

                def record_text(xy, value, *args, **kwargs):
                    captured.append(value)
                    return original_text(xy, value, *args, **kwargs)

                draw.text = record_text
                return draw

            with patch("content.math_topic_board.ImageDraw.Draw", side_effect=record_draw):
                draw_current_step(scene, "Number Patterns", first, 0)
                self.assertIn("Step 1", captured)
                self.assertIn("AI Tutor  |  01/12", captured)
                self.assertFalse(any("2025" in value for value in captured))
                self.assertIn(scene["steps"][0]["board"], captured)
                self.assertNotIn(scene["steps"][1]["board"], captured)
                self.assertNotIn("Step 2", captured)
                captured.clear()
                draw_current_step(scene, "Number Patterns", second, 1)
                self.assertIn("Step 2", captured)
                self.assertIn(scene["steps"][1]["board"], captured)
                self.assertNotIn(scene["steps"][0]["board"], captured)
                self.assertNotIn("Step 1", captured)
            with Image.open(first) as a, Image.open(second) as b:
                self.assertEqual(a.size, (1280, 720))
                self.assertIsNotNone(ImageChops.difference(a, b).getbbox())

    def test_overflow_fails_instead_of_shrinking_equation(self):
        scene = {"number": 1, "scene_count": 12, "title": "Algebra", "year": None, "steps": [{"board": "W" * 95}]}
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(TopicLessonRejected):
                draw_current_step(scene, "Algebra", Path(folder) / "invalid.png", 0)
