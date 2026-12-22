import re
import unittest
from math import isqrt
from statistics import median
from uuid import UUID

from .math_activity_bank import grade_items, make_items, topics, tracks


class NcvPracticeTests(unittest.TestCase):
    levels = {
        "ncv-mathematics": {"2": "power-of-a-power", "3": "factorising-quadratics", "4": "complex-number-products"},
        "ncv-mathematical-literacy": {
            "2": "fencing-and-perimeter",
            "3": "workshop-profit",
            "4": "median-delivery-time",
        },
    }

    def test_new_topics_stay_with_their_subject_and_level(self):
        new = {topic for mapping in self.levels.values() for topic in mapping.values()}
        for track, levels in tracks().items():
            for level in levels:
                expected = self.levels.get(track, {}).get(level)
                self.assertEqual(set(topics(track, level)) & new, {expected} if expected else set())
        for wrong in ("1", "5", "12"):
            self.assertEqual(topics("ncv-mathematics", wrong), [])
        with self.assertRaises(ValueError):
            make_items("ncv-mathematics", "3", "complex-number-products", UUID(int=1))

    def test_recompute_1920_answers_from_the_student_visible_text(self):
        for track, levels in self.levels.items():
            for level, topic in levels.items():
                for seed in range(1, 65):
                    ident = UUID(int=seed)
                    with self.subTest(track=track, level=level, seed=seed):
                        items = make_items(track, level, topic, ident)
                        self.assertEqual(items, make_items(track, level, topic, ident))
                        self.assertEqual(len({item["question"] for item in items}), 5)
                        self.assertEqual([item["number"] for item in items], [1, 2, 3, 4, 5])
                        answers = [self.solve(topic, item["question"]) for item in items]
                        self.assertEqual(grade_items(items, answers), 5)
                        for answer, item in zip(answers, items, strict=True):
                            self.assertIs(type(item["answer"]), int)
                            self.assertIn(str(answer), item["steps"][-1])

    @staticmethod
    def solve(topic, prompt):
        if topic == "power-of-a-power":
            exponent, outer = map(int, re.search(r"\(a\^\((-\d+)\)\)\^(\d+)", prompt).groups())
            denominator = (2 ** (-exponent)) ** outer
            return -(denominator.bit_length() - 1)
        if topic == "factorising-quadratics":
            b, c = map(int, re.search(r"x² - (\d+)x \+ (\d+)", prompt).groups())
            discriminant = b * b - 4 * c
            assert isqrt(discriminant) ** 2 == discriminant
            return (b + isqrt(discriminant)) // 2
        if topic == "complex-number-products":
            real1, imag1, real2, imag2 = map(int, re.findall(r"\d+", prompt)[:4])
            return int((complex(real1, imag1) * complex(real2, imag2)).imag)
        if topic == "fencing-and-perimeter":
            length, width, gate = map(int, re.findall(r"(\d+) m ", prompt))
            return sum([length, length, width, width - gate])
        if topic == "workshop-profit":
            count, sale, materials, stall = map(int, re.findall(r"\d+", prompt))
            return count * (sale - materials) - stall
        if topic == "median-delivery-time":
            times = list(map(int, re.findall(r"\d+", prompt)))
            assert len(times) == 7
            return median(times)
        raise AssertionError(topic)
