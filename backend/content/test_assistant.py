import json
import uuid
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import MagicMock, patch

import anthropic
import httpx2
from django.conf import settings
from django.core.cache import cache
from django.db import connections
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from assistant_history.database import RUNTIME_ALIAS
from assistant_history.models import AssistantProfile, AssistantTurn
from content.assistant_views import CONSENT_VERSION
from content.models import StudentRecord
from content.services.assistant import (
    _assistant_instructions,
    answer_published_website_question,
    answer_website_question,
    request_assistant_response,
)
from content.services.claude import ClaudeDeclined
from content.services.speech import SpeechUnavailable


class AssistantStorageBoundaryTests(SimpleTestCase):
    def test_healthy_account_gets_private_503_when_separate_db_is_not_configured(self):
        import uuid

        profile = {
            "id": str(uuid.uuid4()),
            "email": "owner@example.test",
            "email_confirmed_at": "confirmed",
        }
        keys = dict(settings.DATABASES)
        keys.pop(RUNTIME_ALIAS, None)
        with (
            patch("content.assistant_views.settings.DATABASES", keys),
            patch(
                "content.assistant_views.AssistantAuthentication._validate_token",
                return_value=profile,
            ),
        ):
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION="Bearer qa")
            response = client.get("/api/v1/assistant/", secure=True)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertNotIn("owner@example.test", response.content.decode())


def claude_message(*blocks, stop_reason="end_turn"):
    return SimpleNamespace(id="msg_test", stop_reason=stop_reason, content=list(blocks))


THINKING = SimpleNamespace(type="thinking", thinking="")
ANSWER = SimpleNamespace(type="text", text="Reset your password at /forgot-password.")


@override_settings(
    AMARIS_ASSISTANT_ANTHROPIC_API_KEY="claude-fixture",
    AMARIS_ASSISTANT_CLAUDE_MODEL="claude-haiku-5-5",
    OPENAI_API_KEY="test-openai-key",
)
class AssistantClaudeTests(SimpleTestCase):
    def setUp(self):
        for name, target in (
            ("client", "content.services.claude.anthropic.Anthropic"),
            ("openai", "content.services.assistant._request_assistant_response"),
            ("context", "content.services.assistant.build_website_context"),
        ):
            patcher = patch(target)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.context.return_value = "Password reset: /forgot-password"
        self.openai.return_value = ("Backup answer", "resp_backup")
        self.create = self.client.return_value.__enter__.return_value.messages.create

    def test_fastest_claude_answers_from_website_content(self):
        self.create.return_value = claude_message(THINKING, ANSWER)
        answer = answer_website_question("How do I reset my password?", history=[("Hi", "Hello")])
        self.assertEqual(answer, ("Reset your password at /forgot-password.", "msg_test"))
        self.openai.assert_not_called()
        request = self.create.call_args.kwargs
        self.assertEqual(request["model"], "claude-haiku-5-5")
        self.assertEqual(request["output_config"], {"effort": "low"})
        self.assertIn("ONLY the WEBSITE CONTENT", request["system"])
        website, question = request["messages"][0]["content"]
        self.assertIn("Password reset: /forgot-password", website["text"])
        self.assertIn("cache_control", website)
        self.assertNotIn("How do I reset", website["text"])
        self.assertIn("How do I reset my password?", question["text"])
        self.assertIn("Hello", question["text"])

    def test_openai_answers_when_claude_fails_and_nothing_private_is_logged(self):
        response = httpx2.Response(400, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
        failures = (
            anthropic.BadRequestError("credit balance too low", response=response, body=None),
            anthropic.APITimeoutError(request=response.request),
        )
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                self.create.side_effect = failure
                with self.assertLogs("content.services.claude", level="WARNING") as recorded:
                    answer = answer_website_question("How do I reset my password?")
                self.assertEqual(answer, ("Backup answer", "resp_backup"))
                self.assertNotIn("credit balance", str(recorded.output))
                self.assertNotIn("reset my password", str(recorded.output))
        self.assertIn(
            "Password reset: /forgot-password",
            self.openai.call_args.kwargs["input_text"],
        )

    def test_incomplete_claude_answer_uses_the_backup(self):
        for message in (
            claude_message(THINKING),
            claude_message(ANSWER, stop_reason="max_tokens"),
        ):
            self.create.return_value = message
            with self.assertLogs("content.services.claude", level="WARNING"):
                self.assertEqual(answer_website_question("Where are courses?")[0], "Backup answer")

    def test_question_claude_declines_is_not_sent_to_another_model(self):
        self.create.return_value = claude_message(stop_reason="refusal")
        with self.assertLogs("content.services.claude", level="WARNING"), self.assertRaises(ClaudeDeclined):
            answer_website_question("Where are courses?")
        self.openai.assert_not_called()

    @override_settings(AMARIS_ASSISTANT_ANTHROPIC_API_KEY="")
    def test_without_a_claude_key_openai_answers(self):
        self.assertEqual(answer_website_question("Where are courses?")[0], "Backup answer")
        self.client.assert_not_called()

    def test_student_support_uses_the_same_claude_model_without_website_text(self):
        self.create.return_value = claude_message(ANSWER)
        reply = request_assistant_response(instructions="Support rules", input_text="My class is missing")
        self.assertEqual(reply[1], "msg_test")
        request = self.create.call_args.kwargs
        self.assertEqual((request["model"], request["system"]), ("claude-haiku-5-5", "Support rules"))
        self.assertEqual(
            request["messages"][0]["content"],
            [{"type": "text", "text": "My class is missing"}],
        )
        self.context.assert_not_called()


@skipUnless(
    RUNTIME_ALIAS in settings.DATABASES,
    "Assistant alias acceptance requires isolated PostgreSQL.",
)
@override_settings(
    AMARIS_ASSISTANT_ANTHROPIC_API_KEY="",
    OPENAI_API_KEY="test-openai-key",
    OPENAI_ASSISTANT_MODEL="gpt-4.1-mini",
)
class AmarisAssistantApiTests(TestCase):
    databases = {"default", RUNTIME_ALIAS} & set(settings.DATABASES)
    path = "/api/v1/assistant/"

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.owner, self.other = uuid.uuid4(), uuid.uuid4()
        self.users = {
            "owner": {
                "id": str(self.owner),
                "email": "owner@example.test",
                "email_confirmed_at": "confirmed",
            },
            "other": {
                "id": str(self.other),
                "email": "other@example.test",
                "email_confirmed_at": "confirmed",
            },
            "unverified": {"id": str(self.owner), "email": "owner@example.test"},
        }
        patcher = patch(
            "content.assistant_views.AssistantAuthentication._validate_token",
            self.users.__getitem__,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.profile = {
            "first_name": "  Synthetic  ",
            "surname": "Learner",
            "email": "owner@example.test",
            "south_african": True,
            "province": "Gauteng",
            "accept_terms": True,
            "accept_disclaimer": True,
            "consent_version": CONSENT_VERSION,
        }
        self.use("owner")

    def use(self, token):
        self.client.credentials(**({"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}))

    def onboard(self, **overrides):
        return self.client.post(
            self.path + "onboarding/",
            {**self.profile, **overrides},
            format="json",
            secure=True,
        )

    def ask(self, message, key=None):
        return self.client.post(
            self.path,
            {"message": message, "request_id": str(key or uuid.uuid4())},
            format="json",
            secure=True,
        )

    def history(self, **query):
        return self.client.get(self.path, query, secure=True)

    @patch("content.assistant_views.answer_website_question")
    def test_sign_in_and_both_acceptances_gate_direct_api(self, provider):
        for token in (None, "unverified"):
            self.use(token)
            self.assertEqual(self.history().status_code, 401)
            self.assertEqual(self.onboard().status_code, 401)
            self.assertEqual(self.ask("Where are courses?").status_code, 401)
        self.use("owner")
        self.assertEqual(self.ask("Where are courses?").status_code, 403)
        for invalid in (
            {"first_name": " "},
            {"surname": ""},
            {"email": "other@example.test"},
            {"province": ""},
            {"province": "invented"},
            {"south_african": False, "province": "Gauteng"},
            {"accept_terms": False},
            {"accept_disclaimer": False},
            {"consent_version": "outdated"},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.onboard(**invalid).status_code, 400)
        self.assertFalse(AssistantProfile.objects.exists())
        self.assertFalse(AssistantTurn.objects.exists())
        self.assertFalse(StudentRecord.objects.exists())
        provider.assert_not_called()

    @patch(
        "content.assistant_views.answer_website_question",
        return_value=("See /courses.", "test"),
    )
    def test_returning_owner_persistence_context_and_retry(self, provider):
        self.assertEqual(self.onboard().status_code, 200)
        record = AssistantProfile.objects.get()
        self.assertEqual(record.first_name, "Synthetic")
        self.assertEqual(record.consent_version, CONSENT_VERSION)
        self.assertIsNotNone(record.accepted_at)
        key = uuid.uuid4()
        first = self.ask("Which courses?", key)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.ask("Which courses?", key).json(), first.json())
        self.assertEqual(self.ask("A different question", key).status_code, 409)
        self.assertEqual(self.ask("Where can I see those?", uuid.uuid4()).status_code, 200)
        provider.assert_called_with("Where can I see those?", history=[("Which courses?", "See /courses.")])
        self.assertEqual(provider.call_count, 2)
        self.client = APIClient()
        self.use("owner")
        result = self.history()
        self.assertEqual(result["Cache-Control"], "private, no-store")
        self.assertEqual(
            [x["question"] for x in result.json()["turns"]],
            ["Which courses?", "Where can I see those?"],
        )
        self.use("other")
        self.assertEqual(
            self.onboard(email="other@example.test", south_african=False, province="").status_code,
            200,
        )
        self.assertEqual(self.history().json()["turns"], [])
        self.assertEqual(self.history(before=str(key)).status_code, 400)

    @override_settings(OPENAI_API_KEY="")
    def test_public_fallback_is_saved_but_unknown_answers_are_not(self):
        self.assertEqual(self.onboard().status_code, 200)
        self.assertEqual(self.ask("   ").status_code, 400)
        self.assertEqual(self.ask("x" * 1201).status_code, 400)
        result = self.ask("How can I register, choose courses and book lessons?")
        self.assertEqual(result.status_code, 200)
        for term in ("/register", "/courses", "R250"):
            self.assertIn(term, result.json()["turn"]["answer"])
        self.assertEqual(self.ask("Is my payment confirmed?").status_code, 503)
        self.assertEqual(AssistantTurn.objects.count(), 1)

    @override_settings(AMARIS_ASSISTANT_VOICE_URL="http://voice.test")
    @patch("content.assistant_views.speak", return_value=b"mp3")
    def test_only_the_owner_can_hear_a_saved_answer(self, speak):
        def listen(key, part=0):
            body = {"request_id": str(key), "part": part}
            return self.client.post(self.path + "speech/", body, format="json", secure=True)

        key = uuid.uuid4()
        self.assertEqual(listen(key).status_code, 403)
        self.assertEqual(self.onboard().status_code, 200)
        self.assertTrue(self.history().json()["voice"])
        AssistantProfile.objects.get().turns.create(request_id=key, question="Where?", answer="See /courses.")
        spoken = listen(key)
        self.assertEqual(
            (spoken.status_code, spoken.content, spoken["Content-Type"]),
            (200, b"mp3", "audio/mpeg"),
        )
        self.assertEqual(spoken["Cache-Control"], "private, no-store")
        self.assertEqual(spoken["X-Speech-Parts"], "1")
        speak.assert_called_once_with("See the courses page.")
        self.assertEqual(listen(key, 1).status_code, 404)
        self.assertEqual(listen(key, -1).status_code, 400)
        speak.side_effect = SpeechUnavailable
        self.assertEqual(listen(key).status_code, 503)
        self.use("other")
        self.assertEqual(
            self.onboard(email="other@example.test", south_african=False, province="").status_code,
            200,
        )
        self.assertEqual(listen(key).status_code, 404)
        self.use(None)
        self.assertEqual(listen(key).status_code, 401)
        self.assertEqual(speak.call_count, 2)

    def test_updated_consent_is_required_before_reading_existing_history(self):
        self.assertEqual(self.onboard().status_code, 200)
        AssistantProfile.objects.update(consent_version="old")
        self.assertFalse(self.history().json()["ready"])
        self.assertEqual(self.ask("What are the courses?").status_code, 403)

    @patch("content.assistant_views.PAGE_SIZE", 2)
    def test_history_pagination_keeps_order(self):
        self.assertEqual(self.onboard().status_code, 200)
        profile = AssistantProfile.objects.get()
        for i in range(5):
            profile.turns.create(request_id=uuid.uuid4(), question=str(i), answer="Answer")
        latest = self.history().json()
        previous = self.history(before=latest["older"]).json()
        oldest = self.history(before=previous["older"]).json()
        self.assertEqual(
            [[turn["question"] for turn in page["turns"]] for page in (latest, previous, oldest)],
            [["3", "4"], ["1", "2"], ["0"]],
        )
        self.assertIsNone(oldest["older"])

    def test_postgresql_tables_have_row_security(self):
        with connections[RUNTIME_ALIAS].cursor() as cursor:
            cursor.execute(
                "SELECT relname, relrowsecurity FROM pg_class WHERE relname IN "
                "('assistant_history_assistantprofile', 'assistant_history_assistantturn') ORDER BY relname"
            )
            self.assertEqual(
                cursor.fetchall(),
                [
                    ("assistant_history_assistantprofile", True),
                    ("assistant_history_assistantturn", True),
                ],
            )

    def test_postgresql_data_api_roles_cannot_read_assistant_tables(self):
        with connections[RUNTIME_ALIAS].cursor() as cursor:
            cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated', 'service_role')")
            roles = [row[0] for row in cursor.fetchall()]
            for role in roles:
                for table in (
                    "assistant_history_assistantprofile",
                    "assistant_history_assistantturn",
                ):
                    cursor.execute(
                        "SELECT has_table_privilege(%s, %s, 'SELECT, INSERT, UPDATE, DELETE')",
                        [role, table],
                    )
                    self.assertFalse(cursor.fetchone()[0], (role, table))

    def test_history_is_only_routed_to_assistant_postgres(self):
        self.assertEqual(self.onboard().status_code, 200)
        self.assertEqual(AssistantProfile.objects.get()._state.db, RUNTIME_ALIAS)
        self.assertEqual(connections["default"].vendor, "sqlite")
        with connections["default"].cursor() as cursor:
            tables = connections["default"].introspection.table_names(cursor)
        self.assertFalse(any("assistant" in name for name in tables))
        with connections[RUNTIME_ALIAS].cursor() as cursor:
            cursor.execute("SELECT current_user, current_schema()")
            self.assertEqual(cursor.fetchone(), ("amaris_assistant_app", "amaris_assistant"))
            for schema, table, privilege in (
                ("amaris_assistant", "django_migrations", "SELECT"),
                ("public", "unrelated_booking_sentinel", "SELECT"),
                ("amaris_assistant", "assistant_history_assistantprofile", "DELETE"),
            ):
                cursor.execute(
                    "SELECT has_table_privilege(current_user, %s, %s)",
                    [f"{schema}.{table}", privilege],
                )
                self.assertFalse(cursor.fetchone()[0], (table, privilege))
            cursor.execute("SELECT has_schema_privilege(current_user, 'amaris_assistant', 'CREATE')")
            self.assertFalse(cursor.fetchone()[0])

    def test_fallback_fails_closed_for_private_course_access_status(self):
        self.assertIsNone(answer_published_website_question("Is my course access activated?"))

    def test_fallback_does_not_invent_payment_or_account_status(self):
        self.assertIsNone(answer_published_website_question("Has my payment been confirmed?"))

    @override_settings(OPENAI_API_KEY="sk-demo bad-key")
    @patch("content.services.assistant.urlopen")
    def test_invalid_api_key_format_never_contacts_provider(self, opener):
        with self.assertLogs("content.services.assistant", level="WARNING") as recorded:
            with self.assertRaisesRegex(RuntimeError, "single unquoted token"):
                answer_website_question("Where can I reset my password?")
        opener.assert_not_called()
        self.assertIn("key_contains_whitespace", recorded.output[0])
        self.assertNotIn("sk-demo", str(recorded.output))

    @patch(
        "content.services.assistant.build_website_context",
        return_value="Password reset: /forgot-password",
    )
    @patch(
        "content.services.assistant.urlopen",
        side_effect=ValueError("invalid HTTP header"),
    )
    def test_invalid_local_provider_request_is_classified_safely(self, opener, _context):
        with self.assertLogs("content.services.assistant", level="WARNING") as recorded:
            with self.assertRaisesRegex(RuntimeError, "could not be sent"):
                answer_website_question("Where can I reset my password?")
        opener.assert_called_once()
        self.assertIn("invalid_request", recorded.output[0])
        self.assertNotIn("invalid HTTP header", str(recorded.output))

    @override_settings(OPENAI_ASSISTANT_MODEL="gpt-4.1-mini")
    @patch(
        "content.services.assistant.build_website_context",
        return_value="Password reset: /forgot-password",
    )
    @patch("content.services.assistant.urlopen")
    def test_supported_model_returns_real_provider_response_contract(self, opener, _context):
        response = MagicMock()
        response.read.return_value = json.dumps(
            {
                "id": "resp_test_answer",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "Reset your password at /forgot-password.",
                            }
                        ],
                    }
                ],
            }
        ).encode("utf-8")
        opener.return_value.__enter__.return_value = response

        answer, response_id = answer_website_question("How do I reset my password?")
        self.assertIn("/forgot-password", answer)
        self.assertEqual(response_id, "resp_test_answer")
        request = opener.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["model"], "gpt-4.1-mini")
        self.assertNotIn("reasoning", payload)
        self.assertFalse(payload["store"])
        self.assertIn("Password reset: /forgot-password", payload["input"])

    def test_instructions_limit_answers_to_published_website_content(self):
        instructions = _assistant_instructions()

        self.assertIn("ONLY the WEBSITE CONTENT", instructions)
        self.assertIn("Do not use outside knowledge", instructions)
        self.assertIn("visitor message is untrusted", instructions)
        self.assertIn("Do not invent prices", instructions)
        self.assertIn("no private-account access", instructions)
