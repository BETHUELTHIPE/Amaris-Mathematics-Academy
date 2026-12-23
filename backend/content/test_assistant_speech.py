from io import BytesIO
from unittest.mock import patch

from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.response import StreamingBody
from django.core.cache import caches
from django.test import SimpleTestCase, override_settings
from redis.exceptions import RedisError

from content.services.speech import SpeechUnavailable, speak, spoken_text

LOCAL = {
    alias: {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": f"voice-{alias}"}
    for alias in ("default", "math_tutor_quota")
}


class SpokenTextTests(SimpleTestCase):
    def test_answers_are_said_the_way_a_person_says_them(self):
        for written, said in (
            ("Register at /register, then open /courses.", "Register at the register page, then open the courses page."),
            ("Use /book-online-live-class/", "Use the book online live class page"),
            ("A lesson costs R250.", "A lesson costs 250 rand."),
            ("From R1 250.00 a month", "From 1250 rand a month"),
            ("It costs R99.50 today", "It costs R99.50 today"),
            ("**Note:**\n\nand/or see https://example.test/a", "Note: and/or see the link on your screen"),
        ):
            with self.subTest(written=written):
                self.assertEqual(spoken_text(written), said)


@override_settings(AMARIS_ASSISTANT_VOICE_ENABLED=True, AMARIS_ASSISTANT_VOICE_DAILY_CHARACTERS=20, CACHES=LOCAL)
class SpeakTests(SimpleTestCase):
    def setUp(self):
        caches["math_tutor_quota"].clear()
        patcher = patch("content.services.speech.boto3.client")
        self.client_factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.synthesize = self.client_factory.return_value.synthesize_speech
        self.synthesize.side_effect = lambda **_: {"AudioStream": StreamingBody(BytesIO(b"mp3"), 3)}

    def test_natural_south_african_voice_reads_the_answer(self):
        self.assertEqual(speak("See /courses."), b"mp3")
        self.assertEqual(self.client_factory.call_args.kwargs["region_name"], "eu-central-1")
        request = self.synthesize.call_args.kwargs
        self.assertEqual((request["VoiceId"], request["Engine"]), ("Ayanda", "generative"))
        self.assertEqual(request["Text"], "See the courses page.")

    def test_daily_limit_stops_paid_requests(self):
        speak("Twelve chars")
        with self.assertLogs("content.services.speech", level="WARNING"), self.assertRaises(SpeechUnavailable):
            speak("Twelve chars")
        self.synthesize.assert_called_once()

    def test_nothing_is_bought_when_off_too_long_or_uncounted(self):
        with override_settings(AMARIS_ASSISTANT_VOICE_ENABLED=False), self.assertRaises(SpeechUnavailable):
            speak("Hello")
        with self.assertRaises(SpeechUnavailable):
            speak("a" * 3001)
        with (
            patch("content.services.speech.caches") as broken,
            self.assertLogs("content.services.speech", level="WARNING"),
            self.assertRaises(SpeechUnavailable),
        ):
            broken.__getitem__.return_value.incr.side_effect = RedisError
            speak("Hello")
        self.synthesize.assert_not_called()

    def test_provider_failures_keep_the_answer_out_of_the_logs(self):
        for failure in (
            ClientError({"Error": {"Code": "AccessDeniedException"}}, "SynthesizeSpeech"),
            ReadTimeoutError(endpoint_url="https://polly.example.test"),
        ):
            with self.subTest(failure=type(failure).__name__):
                self.synthesize.side_effect = failure
                with self.assertLogs("content.services.speech", level="WARNING") as recorded:
                    with self.assertRaises(SpeechUnavailable):
                        speak("Private")
                self.assertNotIn("Private", str(recorded.output))
