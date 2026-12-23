from datetime import timedelta
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentPrincipal
from .math_guardian_models import MathTutorGuardianAuthorization as Authorization
from .math_tutor_guardians import guardian_recipient
from .models import StudentRecord


@override_settings(AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED=True, AMARIS_MATH_GUARDIAN_REPORTS_ENABLED=True)
class GuardianAuthorizationTests(APITestCase):
    def setUp(self):
        self.path = reverse("student-math-guardian")
        self.learner = self._learner("first")
        self.other = self._learner("other")
        self.reviewer = get_user_model().objects.create(username="locked-test-admin", is_superuser=True)
        self._login(self.learner)
        payments = patch("content.math_tutor_guardians.paid_access", return_value=True)
        self.paid_access = payments.start()
        self.addCleanup(payments.stop)

    def _learner(self, name):
        return StudentRecord.objects.create(
            supabase_user_id=uuid4(),
            email=f"{name}@example.test",
            first_name="QA",
            last_name=name,
        )

    def _login(self, actor):
        self.client.force_authenticate(SupabaseStudentPrincipal(actor, str(actor.supabase_user_id), actor.email))

    def _nominate(self, email="verified@example.test"):
        response = self.client.put(self.path, {"email": email}, format="json", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response.data["status"], "pending_review")
        return response.data["authorization_id"]

    def _review(self, nomination, *, attested=True, basis=Authorization.Basis.MINOR):
        call_command(
            "review_math_guardian",
            nomination,
            reviewer_id=self.reviewer.pk,
            days=90,
            evidence_ref=uuid4(),
            basis=basis,
            verified_authority_and_mailbox=attested,
            stdout=StringIO(),
        )

    def test_verification_does_not_follow_replaced_email(self):
        first = self._nominate()
        self.assertIsNone(guardian_recipient(self.learner.pk))
        with self.assertRaises(CommandError):
            self._review(first, attested=False)
        self._review(first)
        self.assertEqual(guardian_recipient(self.learner.pk), (first, "verified@example.test"))
        second = self._nominate("replacement@example.test")
        self.assertNotEqual(second, first)
        self.assertIsNone(guardian_recipient(self.learner.pk))
        self.assertEqual(Authorization.objects.get(pk=first).email, "")
        with self.assertRaises(CommandError):
            self._review(first)
        self._review(second, basis=Authorization.Basis.ADULT)
        self.assertEqual(guardian_recipient(self.learner.pk), (second, "replacement@example.test"))

    def test_anonymous_denied_and_another_student_cannot_read_or_revoke(self):
        first = self._nominate()
        self._review(first)
        self._login(self.other)
        self.assertEqual(self.client.get(self.path, secure=True).data["status"], "not_set")
        self.assertEqual(self.client.delete(self.path, secure=True).status_code, 204)
        self.assertEqual(guardian_recipient(self.learner.pk).authorization_id, first)
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.get(self.path, secure=True).status_code, (401, 403))

    def test_no_reports_when_disabled_and_learner_can_revoke(self):
        first = self._nominate()
        self._review(first)
        with self.settings(AMARIS_MATH_GUARDIAN_REPORTS_ENABLED=False):
            self.assertIsNone(guardian_recipient(self.learner.pk))
        with self.settings(AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED=False):
            self.assertEqual(self.client.get(self.path, secure=True).status_code, 404)
            self.assertIsNone(guardian_recipient(self.learner.pk))
            self.assertEqual(self.client.delete(self.path, secure=True).status_code, 204)
        self.assertIsNone(guardian_recipient(self.learner.pk))
        self.assertEqual(Authorization.objects.get(pk=first).email, "")

    def test_expired_address_is_not_deliverable_and_can_be_renominated(self):
        first = self._nominate()
        self._review(first)
        Authorization.objects.filter(pk=first).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertIsNone(guardian_recipient(self.learner.pk))
        self.assertNotEqual(self._nominate(), first)

    def test_no_self_nomination_and_no_delivery_for_unpaid_or_inactive(self):
        response = self.client.put(self.path, {"email": self.learner.email.upper()}, format="json", secure=True)
        self.assertEqual(response.status_code, 400)
        first = self._nominate()
        self._review(first)
        self.paid_access.return_value = False
        self.assertIsNone(guardian_recipient(self.learner.pk))
        self.assertEqual(self.client.delete(self.path, secure=True).status_code, 204)
        self.paid_access.return_value = True
        fresh = self._nominate()
        self._review(fresh)
        StudentRecord.objects.filter(pk=self.learner.pk).update(is_active=False)
        self.assertIsNone(guardian_recipient(self.learner.pk))

    def test_review_fails_for_non_superuser_and_revoked_review_stops_delivery(self):
        first = self._nominate()
        self.reviewer.is_superuser = False
        self.reviewer.save(update_fields=["is_superuser"])
        with self.assertRaises(CommandError):
            self._review(first)
        self.reviewer.is_superuser = True
        self.reviewer.save(update_fields=["is_superuser"])
        self._review(first)
        self.assertIsNotNone(guardian_recipient(self.learner.pk))
        self.reviewer.is_active = False
        self.reviewer.save(update_fields=["is_active"])
        self.assertIsNone(guardian_recipient(self.learner.pk))

    def test_postgresql_guardian_table_has_no_data_api_access(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row security is tested in isolated CI")
        table = Authorization._meta.db_table
        with connection.cursor() as cursor:
            cursor.execute("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", [table])
            self.assertEqual(cursor.fetchone(), (True,))
            cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
            for (role,) in cursor.fetchall():
                for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    cursor.execute("SELECT has_table_privilege(%s, %s, %s)", [role, table, privilege])
                    self.assertEqual(cursor.fetchone(), (False,))
