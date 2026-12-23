"""Speak text for the website over HTTP. Only the website's own server may reach it.

POST /speak {"text": "..."} returns MP3. GET /health answers once the model is ready.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

import speaker

MAX_CHARACTERS = 1000
MAX_BODY = 8000
# One request speaks at a time. A visitor who would wait longer hears their device's voice instead.
WAIT_SECONDS = 6
speaking = Lock()


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def reply(self, status: int, body: bytes = b"", content_type: str = "text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404)

    def do_POST(self):
        if self.path != "/speak":
            return self.reply(404)
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 < length <= MAX_BODY:
                raise ValueError
            text = json.loads(self.rfile.read(length))["text"].strip()
            if not 0 < len(text) <= MAX_CHARACTERS:
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400)
        if not speaking.acquire(timeout=WAIT_SECONDS):
            return self.reply(503)
        try:
            audio = speaker.speak(text)
        except Exception as exc:  # noqa: BLE001  # One failed answer must not stop the voice.
            # Never log the text: it belongs to one visitor.
            print(f"Voice failure: {type(exc).__name__}", flush=True)
            return self.reply(500)
        finally:
            speaking.release()
        self.reply(200, audio, "audio/mpeg")

    def log_message(self, *_args):
        """Keep routine requests out of the logs."""


def main():
    speaker.speak("Hello.")
    # Containers in one ECS task share this address, and nothing outside the task can reach it.
    host, port = os.environ.get("VOICE_HOST", "127.0.0.1"), int(os.environ.get("VOICE_PORT", "8090"))
    print("The voice is ready.", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
