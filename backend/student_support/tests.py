from unittest.mock import patch
from uuid import uuid4

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from content.testing import REGISTRATION

from .models import StudentSupportTurn


class StudentSupportTests(TestCase):
    url = "/api/v1/student/support/"

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.accounts = {
            "owner": {"id": str(uuid4()), "email": "owner@example.test", "email_confirmed_at": "confirmed"},
            "other": {"id": str(uuid4()), "email": "other@example.test", "email_confirmed_at": "confirmed"},
            "unverified": {"id": str(uuid4()), "email": "new@example.test"},
        }
        for account in self.accounts.values():
            account["user_metadata"] = REGISTRATION
        auth = patch("content.authentication.SupabaseStudentAuthentication._validate_token", self.accounts.__getitem__)
        auth.start()
        self.addCleanup(auth.stop)
        self.use("owner")

    def use(self, token):
        self.client.credentials(**({"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}))

    def history(self, **query):
        return self.client.get(self.url, query, secure=True)

    def write(self, **data):
        return self.client.post(self.url, data, format="json", secure=True)

    def send(self, generation, *, kind="complaint", message="I paid but my class is unavailable.", key=None):
        return self.write(
            action="send", generation=generation, request_id=str(key or uuid4()), kind=kind, message=message
        )

    def test_verified_student_and_private_history(self):
        for token in (None, "unverified"):
            self.use(token)
            self.assertEqual(self.history().status_code, 401)
            self.assertEqual(self.write(action="clear", generation=str(uuid4())).status_code, 401)
        self.use("owner")
        history = self.history()
        self.assertEqual(history["Cache-Control"], "private, no-store")
        generation = history.json()["generation"]
        with patch("student_support.views.support_reply", return_value="Check Orders & payments."):
            turn = self.send(generation).json()["turn"]
        self.use("other")
        other = self.history().json()
        self.assertEqual(other["turns"], [])
        self.assertEqual(self.history(before=turn["id"]).status_code, 404)
        self.assertEqual(
            self.write(
                action="feedback", generation=other["generation"], request_id=turn["id"], outcome="unhappy"
            ).status_code,
            404,
        )
        self.assertEqual(self.write(action="clear", generation=generation).status_code, 409)
        self.use("owner")
        self.assertEqual(self.history().json()["turns"], [turn])

    @patch("student_support.policies.request_assistant_response", return_value=("Try the booking page.", "fixture"))
    def test_policy_context_redaction_retry_and_escalation(self, provider):
        generation = self.history().json()["generation"]
        key = uuid4()
        message = "I paid. My email is student@example.test; password: danger123 and OTP: 123456."
        first = self.send(generation, message=message, key=key).json()["turn"]
        self.assertEqual(first["reply"], "Try the booking page.")
        self.assertIn("Are you happy", first["question"])
        self.assertEqual(first["closing"], "")
        for private in ("student@example.test", "danger123", "123456", "owner@example.test"):
            self.assertNotIn(private, provider.call_args.kwargs["input_text"])
            self.assertNotIn(private, first["message"])
        self.assertIn("Please do not pay again", provider.call_args.kwargs["input_text"])
        self.assertEqual(self.send(generation, message=message, key=key).json()["turn"], first)
        self.assertEqual(self.send(generation, message="Different message", key=key).status_code, 409)
        provider.assert_called_once()
        result = self.write(action="feedback", generation=generation, request_id=str(key), outcome="unhappy")
        self.assertEqual(result.json()["turn"]["outcome"], "unhappy")
        self.assertIn("Thank you for bringing your complaint", result.json()["turn"]["closing"])
        history = self.history().json()
        self.assertEqual(history["turns"][0]["outcome"], "unhappy")
        self.assertEqual(history["turns"][0]["closing"], result.json()["turn"]["closing"])
        self.assertEqual(history["contact"]["phone"], "071 415 6665")
        self.assertEqual(history["contact"]["email"], "bethuelmoukangwe8@gmail.com")

    @patch("student_support.policies.request_assistant_response", side_effect=RuntimeError("unavailable"))
    def test_provider_failure_keeps_complaint_and_suggestion(self, _provider):
        generation = self.history().json()["generation"]
        complaint = self.send(generation, message="Can I cancel my class and get a refund?").json()["turn"]
        self.assertIn("Payment Policy", complaint["reply"])
        accepted = self.write(action="feedback", generation=generation, request_id=complaint["id"], outcome="satisfied")
        self.assertEqual(accepted.json()["turn"]["outcome"], "satisfied")
        self.assertIn("will take your feedback into consideration", accepted.json()["turn"]["closing"])
        suggestion = self.send(generation, kind="suggestion", message="Please add a timetable view.").json()["turn"]
        self.assertFalse(suggestion["question"])
        self.assertIn("saved", suggestion["reply"])
        self.assertIn("Thank you for sharing your suggestion", suggestion["closing"])
        self.assertIn("will take your feedback into consideration", suggestion["closing"])
        self.assertEqual(StudentSupportTurn.objects.count(), 2)

    @patch("student_support.views.support_reply", return_value="Check your booking.")
    def test_typed_dissatisfaction_also_escalates(self, provider):
        generation = self.history().json()["generation"]
        self.assertEqual(self.send(generation).status_code, 200)
        response = self.send(generation, message="No, I’m still unhappy.").json()["turn"]
        self.assertEqual(response["outcome"], "unhappy")
        self.assertFalse(response["question"])
        self.assertIn("will take your feedback into consideration", response["closing"])
        provider.assert_called_once()

    def test_clear_deletes_existing_messages_and_rejects_a_reply_in_flight(self):
        generation = self.history().json()["generation"]
        with patch("student_support.views.support_reply", return_value="Previous answer."):
            self.assertEqual(self.send(generation).status_code, 200)

        def clear_while_waiting(*_args):
            cleared = self.write(action="clear", generation=generation).json()
            self.assertNotEqual(cleared["generation"], generation)
            self.assertEqual(cleared["turns"], [])
            return "This reply arrived after Clear chat."

        with patch("student_support.views.support_reply", side_effect=clear_while_waiting):
            self.assertEqual(self.send(generation).status_code, 409)
        self.assertEqual(self.history().json()["turns"], [])
        self.assertFalse(StudentSupportTurn.objects.exists())
