"""Fast checks that need neither the model nor its packages."""

import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server
import speaker


class PronounceTests(unittest.TestCase):
    def test_only_misread_words_change(self):
        for written, said in (
            ("CAPS and IEB learners", "CAPS and I-E-B learners"),
            ("What is AWS?", "What is A-W-S?"),
            ("Read our FAQs", "Read our F-A-Qs"),
            ("Call 071 415 6665.", "Call 0 7 1, 4 1 5, 6 6 6 5."),
            ("It costs 1250 rand in 2026", "It costs 1250 rand in 2026"),
        ):
            with self.subTest(written=written):
                self.assertEqual(speaker.pronounce(written), said)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        patcher = patch("speaker.speak", return_value=b"mp3")
        self.speak = patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, body, path="/speak"):
        try:
            with urlopen(
                Request(f"http://127.0.0.1:{self.server.server_port}{path}", data=body),
                timeout=5,
            ) as reply:
                return reply.status, reply.headers["Content-Type"], reply.read()
        except HTTPError as error:
            with error:
                return error.code, error.headers["Content-Type"], error.read()

    def test_text_becomes_audio(self):
        self.assertEqual(
            self.post(json.dumps({"text": " Hello "}).encode()),
            (200, "audio/mpeg", b"mp3"),
        )
        self.speak.assert_called_once_with("Hello")

    def test_bad_requests_never_reach_the_model(self):
        for body in (
            b"no",
            b"[]",
            b"{}",
            b'{"text": 1}',
            b'{"text": " "}',
            json.dumps({"text": "a" * 1001}).encode(),
        ):
            with self.subTest(body=body[:20]):
                self.assertEqual(self.post(body)[0], 400)
        self.assertEqual(self.post(b"{}", "/other")[0], 404)
        self.speak.assert_not_called()

    def test_a_long_queue_is_turned_away(self):
        with patch("server.WAIT_SECONDS", 0.05), server.speaking:
            self.assertEqual(self.post(b'{"text": "Hello"}')[0], 503)

    def test_a_failure_releases_the_voice_and_hides_the_text(self):
        self.speak.side_effect = RuntimeError("Private")
        with patch("builtins.print") as log:
            self.assertEqual(self.post(b'{"text": "Private"}')[::2], (500, b""))
        self.assertNotIn("Private", str(log.call_args))
        self.speak.side_effect = None
        self.assertEqual(self.post(b'{"text": "Hello"}')[0], 200)


if __name__ == "__main__":
    unittest.main()
