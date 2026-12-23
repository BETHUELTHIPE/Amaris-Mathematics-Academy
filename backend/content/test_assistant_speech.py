import json
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from django.test import SimpleTestCase, override_settings

from content.services.speech import SpeechUnavailable, speak, spoken_parts, spoken_text


class SpokenTextTests(SimpleTestCase):
    def test_answers_are_said_the_way_a_person_says_them(self):
        for written, said in (
            (
                "Use /register, then /courses.",
                "Use the register page, then the courses page.",
            ),
            ("Use /book-online-live-class/", "Use the book online live class page"),
            ("A lesson costs R250.", "A lesson costs 250 rand."),
            ("From R1 250.00 a month", "From 1250 rand a month"),
            ("It costs R99.50 today", "It costs R99.50 today"),
            (
                "**Note:**\n\nand/or see https://example.test/a",
                "Note: and/or see the link on your screen",
            ),
        ):
            with self.subTest(written=written):
                self.assertEqual(spoken_text(written), said)

    def test_long_answers_are_split_between_sentences(self):
        answer = "Welcome to Amaris. " + "Choose a course that suits your level and grade. " * 4 + "Then pay R250.00."
        parts = spoken_parts(answer)
        self.assertEqual(" ".join(parts), spoken_text(answer))
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(part) <= 120 and part.endswith(".") for part in parts))
        self.assertEqual(spoken_parts(" "), [])


@override_settings(AMARIS_ASSISTANT_VOICE_URL="http://127.0.0.1:8090")
class SpeakTests(SimpleTestCase):
    def setUp(self):
        patcher = patch(
            "content.services.speech.urlopen",
            side_effect=lambda *_, **__: BytesIO(b"mp3"),
        )
        self.urlopen = patcher.start()
        self.addCleanup(patcher.stop)

    def test_text_is_spoken_by_the_voice_service(self):
        self.assertEqual(speak("See the courses page."), b"mp3")
        request = self.urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8090/speak")
        self.assertEqual(json.loads(request.data), {"text": "See the courses page."})

    def test_off_or_too_long_never_calls_the_service(self):
        with override_settings(AMARIS_ASSISTANT_VOICE_URL=""), self.assertRaises(SpeechUnavailable):
            speak("Hello")
        with self.assertRaises(SpeechUnavailable):
            speak("a" * 1001)
        self.urlopen.assert_not_called()

    def test_failures_keep_the_answer_out_of_the_logs(self):
        for failure in (
            HTTPError("http://voice.test", 503, "busy", None, None),
            TimeoutError(),
        ):
            with self.subTest(failure=type(failure).__name__):
                self.urlopen.side_effect = failure
                with self.assertLogs("content.services.speech", level="WARNING") as recorded:
                    with self.assertRaises(SpeechUnavailable):
                        speak("Private")
                self.assertNotIn("Private", str(recorded.output))
