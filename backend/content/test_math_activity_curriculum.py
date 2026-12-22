"""Check the student-visible text against independently calculated answers."""

import re
import unittest
from fractions import Fraction
from math import isqrt
from uuid import UUID

from .math_activity_bank import grade_items, make_items, topics


class CurriculumPracticeTests(unittest.TestCase):
    cases = {
        "caps-mathematics": {
            "7": "rectangle-perimeter",
            "8": "pythagoras",
            "9": "straight-line-gradient",
            "10": "exponent-laws",
            "11": "compound-growth",
            "12": "derivative-at-a-point",
        },
        "caps-mathematical-literacy": {
            "10": "unit-prices",
            "11": "painting-and-area",
            "12": "map-scales",
        },
    }

    def test_catalog_exposes_the_new_set_only_at_the_mapped_levels(self):
        new_topics = {topic for levels in self.cases.values() for topic in levels.values()}
        for track in (*self.cases, "ncv-mathematics", "ncv-mathematical-literacy"):
            for level in (str(n) for n in range(2, 14)):
                expected = self.cases.get(track, {}).get(level)
                self.assertEqual(set(topics(track, level)) & new_topics, {expected} if expected else set())
        with self.assertRaises(ValueError):
            make_items("caps-mathematics", "7", "derivative-at-a-point", UUID(int=1))

    def test_visible_questions_and_rubrics_match_independent_math(self):
        for track, levels in self.cases.items():
            for level, topic in levels.items():
                with self.subTest(track=track, level=level, topic=topic):
                    for seed in range(1, 65):
                        items = make_items(track, level, topic, UUID(int=seed))
                        self.assertEqual(items, make_items(track, level, topic, UUID(int=seed)))
                        self.assertEqual(len({item["question"] for item in items}), 5)
                        answers = []
                        for item in items:
                            result = self.solve(topic, item["question"])
                            self.assertEqual(result, int(result))
                            self.assertIs(type(item["answer"]), int)
                            self.assertEqual(item["answer"], result, item["question"])
                            self.assertIn(str(int(result)), item["steps"][-1])
                            answers.append(int(result))
                        self.assertEqual(grade_items(items, answers), 5)
                        answers[-1] += 1
                        self.assertEqual(grade_items(items, answers), 4)

    def solve(self, topic, question):
        nums = [int(value) for value in re.findall(r"-?\d+", question)]
        if topic == "rectangle-perimeter":
            a, b = nums
            return sum([a, b, a, b])
        if topic == "pythagoras":
            a, b = nums
            root = isqrt(a**2 + b**2)
            self.assertEqual(root**2, a**2 + b**2)
            return root
        if topic == "straight-line-gradient":
            x1, y1, x2, y2 = nums
            return Fraction(y2 - y1, x2 - x1)
        if topic == "exponent-laws":
            top, bottom, _ = nums
            at_two = Fraction(2**top, 2**bottom)
            self.assertEqual(at_two.denominator, 1)
            self.assertEqual(at_two.numerator.bit_count(), 1)
            return at_two.numerator.bit_length() - 1
        if topic == "compound-growth":
            balance, rate = nums
            return balance * (1 + Fraction(rate, 100)) ** 2
        if topic == "derivative-at-a-point":
            a, b, c, point = nums

            # The centred difference is exact for a quadratic.
            def f(t):
                return a * t**2 + b * t + c

            return Fraction(f(point + 1) - f(point - 1), 2)
        if topic == "unit-prices":
            count, total = nums
            return Fraction(total, count)
        if topic == "painting-and-area":
            width, height, panel_width, panel_height = nums
            self.assertLess(panel_width, width)
            self.assertLess(panel_height, height)
            return width * (height - panel_height) + (width - panel_width) * panel_height
        if topic == "map-scales":
            one, ratio, distance = nums
            self.assertEqual(one, 1)
            return Fraction(ratio * distance, 100 * 1000)
        self.fail(f"No independent rule for {topic}")
