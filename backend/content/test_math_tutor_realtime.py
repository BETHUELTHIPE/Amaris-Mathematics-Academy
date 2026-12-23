import base64
import io
import json
import wave
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from .math_tutor_realtime import RealtimeNarrationUnavailable, realtime_narration


class RealtimeNarrationTests(SimpleTestCase):
    def setup_socket(self, events):
        conn = Mock()
        conn.recv.side_effect = [json.dumps(event) for event in events]
        call = patch("content.math_tutor_realtime.websocket.create_connection", return_value=conn)
        create = call.start()
        self.addCleanup(call.stop)
        return conn, create

    @staticmethod
    def events(pcm, *, response_id="response-private", completed="completed"):
        return [
            {"type": "session.created"},
            {"type": "session.updated"},
            {"type": "response.created", "response": {"id": "response-private"}},
            {
                "type": "response.output_audio.delta",
                "response_id": response_id,
                "delta": base64.b64encode(pcm).decode(),
            },
            {"type": "response.done", "response": {"id": "response-private", "status": completed}},
        ]

    def test_complete_correlated_audio_is_a_standard_wav(self):
        pcm = b"\xe8\x03\x18\xfc" * 24000
        conn, create = self.setup_socket(self.events(pcm))
        result = realtime_narration(key="fixture-only-key", voice="marin", text="Subtract three. X equals four.")
        with wave.open(io.BytesIO(result), "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 24000))
            self.assertEqual(wav.readframes(wav.getnframes()), pcm)
        self.assertEqual(create.call_args.args[0], "wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini")
        self.assertEqual(create.call_args.kwargs["redirect_limit"], 0)
        self.assertTrue(create.call_args.kwargs["sslopt"]["check_hostname"])
        sent = [json.loads(x.args[0]) for x in conn.send.call_args_list]
        self.assertEqual([x["type"] for x in sent], ["session.update", "response.create"])
        self.assertEqual(sent[1]["response"]["conversation"], "none")
        self.assertNotIn("fixture-only-key", str(sent))
        conn.close.assert_called_once()

    def test_aborts_and_closes_on_unrelated_audio(self):
        conn, _ = self.setup_socket(self.events(b"\x01\x02" * 2000, response_id="wrong"))
        with self.assertRaises(RealtimeNarrationUnavailable):
            realtime_narration(key="key", voice="marin", text="Valid text.")
        conn.close.assert_called_once()

    def test_unfinished_or_silent_stream_is_not_a_lesson(self):
        for pcm, status in [(bytes(4000), "completed"), (b"\x01\x02" * 2000, "incomplete")]:
            with self.subTest(status=status):
                conn, _ = self.setup_socket(self.events(pcm, completed=status))
                with self.assertRaises(RealtimeNarrationUnavailable):
                    realtime_narration(key="key", voice="marin", text="Valid text.")
                conn.close.assert_called_once()

    def test_provider_billing_error_is_not_disclosed(self):
        private_value = "PRIVATE_PROVIDER_BODY_DO_NOT_RETURN"
        conn, _ = self.setup_socket(
            [{"type": "error", "error": {"code": "credit_balance_exhausted", "message": private_value}}]
        )
        with self.assertRaises(RealtimeNarrationUnavailable) as raised:
            realtime_narration(key="key", voice="marin", text="Valid text.")
        self.assertNotIn(private_value, str(raised.exception))
        conn.close.assert_called_once()

    def test_invalid_voice_or_oversized_text_never_connects(self):
        with patch("content.math_tutor_realtime.websocket.create_connection") as connect:
            with self.assertRaises(RealtimeNarrationUnavailable):
                realtime_narration(key="key", voice="not-a-voice", text="Valid text.")
            with self.assertRaises(RealtimeNarrationUnavailable):
                realtime_narration(key="key", voice="marin", text="x" * 391)
            connect.assert_not_called()
