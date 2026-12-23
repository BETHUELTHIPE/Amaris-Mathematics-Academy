"""Claude answers first and OpenAI is the backup. No live provider calls."""

import json
from unittest.mock import patch

import anthropic
import httpx2
from django.test import SimpleTestCase, override_settings

from content.math_tutor_views import ClarificationRequired, Unavailable, provider, solve_problem, tutor_configured
from content.test_math_tutor import provider_answer

CURRICULUM = {"references": [{"id": "fixture", "kind": "textbook", "excerpt": "Synthetic excerpt."}]}
QUESTION = [{"type": "input_text", "text": "Solve 2x + 3 = 11."}]
ANSWER = json.loads(provider_answer())["output"][0]["content"][0]["text"]
BACKUP = "content.math_tutor_views.build_opener"
RealClient = anthropic.Anthropic


@override_settings(
    AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY="claude-fixture",
    AMARIS_MATH_TUTOR_API_KEY="openai-fixture",
    AMARIS_MATH_TUTOR_MODEL="backup-model",
)
class ClaudeFirstTests(SimpleTestCase):
    def setUp(self):
        self.requests = []
        self.status, self.stop_reason, self.text = 200, "end_turn", ANSWER
        self.error = None
        client = patch("content.math_tutor_claude.anthropic.Anthropic", side_effect=self.client_for)
        client.start()
        self.addCleanup(client.stop)
        backup = patch(BACKUP)
        self.backup = backup.start()
        self.addCleanup(backup.stop)
        self.backup.return_value.open.return_value.__enter__.return_value.read.return_value = provider_answer()

    def client_for(self, **options):
        self.assertEqual(options["max_retries"], 0)
        return RealClient(**options, http_client=httpx2.Client(transport=httpx2.MockTransport(self.reply)))

    def reply(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        if self.status != 200:
            error = {"type": "error", "error": {"type": "api_error", "message": "private provider detail"}}
            return httpx2.Response(self.status, json=error)
        content = [{"type": "thinking", "thinking": "", "signature": "x"}]
        if self.text is not None:
            content.append({"type": "text", "text": self.text})
        return httpx2.Response(
            200,
            json={
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-6",
                "content": content,
                "stop_reason": self.stop_reason,
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    def sent(self):
        return json.loads(self.requests[-1].content)

    def test_claude_answers_and_the_backup_is_not_called(self):
        result = solve_problem(QUESTION, CURRICULUM)
        self.assertEqual(result["answer"], "x is 4.")
        self.backup.assert_not_called()
        sent = self.sent()
        self.assertEqual(sent["model"], "claude-sonnet-5-6")
        self.assertEqual(self.requests[-1].headers["Authorization"], "Bearer claude-fixture")
        self.assertIn("Synthetic excerpt.", sent["system"][1]["text"])
        content = [{"type": "text", "text": "Solve 2x + 3 = 11."}]
        self.assertEqual(sent["messages"], [{"role": "user", "content": content}])
        schema = sent["output_config"]["format"]["schema"]
        self.assertEqual(schema["properties"]["status"]["enum"], ["solved", "clarify"])
        self.assertEqual(sent["fallbacks"], "default")

    def test_opus_reads_uploaded_photos_and_pdf_pages(self):
        photo = {"type": "input_image", "image_url": "data:image/jpeg;base64,cGhvdG8=", "detail": "high"}
        pages = {"type": "input_file", "filename": "p.pdf", "file_data": "data:application/pdf;base64,cGRm"}
        solve_problem([*QUESTION, photo, pages], CURRICULUM, expert=True)
        sent = self.sent()
        self.assertEqual(sent["model"], "claude-opus-5-6")
        self.assertEqual(
            sent["messages"][0]["content"][1:],
            [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "cGhvdG8="}},
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "cGRm"}},
            ],
        )

    def test_backup_answers_when_claude_cannot(self):
        cases = [
            {"status": 400},
            {"status": 401},
            {"status": 429},
            {"status": 529},
            {"error": httpx2.ReadTimeout("slow")},
            {"error": httpx2.ConnectError("down")},
            {"stop_reason": "max_tokens"},
            {"stop_reason": "schema_enforcement_failed"},
            {"text": None},
        ]
        for case in cases:
            with self.subTest(case=str(case)):
                self.status, self.stop_reason, self.text, self.error = 200, "end_turn", ANSWER, None
                self.backup.reset_mock()
                for name, value in case.items():
                    setattr(self, name, value)
                before = len(self.requests)
                with self.assertLogs("content", "WARNING") as logs:
                    self.assertEqual(solve_problem(QUESTION, CURRICULUM)["answer"], "x is 4.")
                self.assertEqual(len(self.requests), before + 1)
                sent = self.backup.return_value.open.call_args.args[0]
                self.assertEqual(sent.full_url, "https://api.openai.com/v1/responses")
                self.assertEqual(json.loads(sent.data)["model"], "backup-model")
                self.assertNotIn("private provider detail", str(logs.output))
                self.assertNotIn("Solve 2x", str(logs.output))

    def test_a_declined_request_is_not_passed_to_the_backup(self):
        self.stop_reason, self.text = "refusal", None
        with self.assertRaises(ClarificationRequired):
            solve_problem(QUESTION, CURRICULUM)
        self.backup.assert_not_called()

    def test_claude_answers_pass_the_same_source_checks(self):
        answer = json.loads(ANSWER)
        answer["steps"][0]["source_ids"] = ["external-unapproved"]
        self.text = json.dumps(answer)
        with self.assertRaises(ClarificationRequired):
            solve_problem(QUESTION, CURRICULUM)

    @override_settings(AMARIS_MATH_TUTOR_API_KEY="")
    def test_without_a_backup_key_a_claude_failure_is_unavailable(self):
        self.assertTrue(tutor_configured())
        self.status = 529
        with self.assertRaises(Unavailable):
            solve_problem(QUESTION, CURRICULUM)

    @override_settings(AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY="")
    def test_openai_answers_alone_without_a_claude_key(self):
        solve_problem(QUESTION, CURRICULUM)
        self.assertEqual(self.requests, [])
        self.backup.assert_called_once()

    def test_speech_goes_to_openai(self):
        provider("audio/speech", {"input": "Hello"}, maximum=200_000, accept="audio/mpeg")
        self.assertEqual(self.requests, [])
        self.backup.assert_called_once()
