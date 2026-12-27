from __future__ import annotations

import uuid
from unittest.mock import patch

from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APITestCase

from content.authentication import SupabaseStudentAuthentication, SupabaseStudentPrincipal
from content.models import StudentRecord
from content.student_reads import READS


class StudentReadsTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="reader@example.test",
            first_name="Reading",
            last_name="Together",
            curriculum="caps",
            academic_level="Grade 10",
        )
        principal = SupabaseStudentPrincipal(
            student=self.student, supabase_user_id=str(self.student.supabase_user_id), email=self.student.email
        )
        signed_in = patch.object(SupabaseStudentAuthentication, "authenticate", return_value=(principal, {}))
        self.signed_in = signed_in.start()
        self.addCleanup(signed_in.stop)

    def ask(self, *names):
        return self.client.get(reverse("student-reads"), {"names": ",".join(names)}, secure=True)

    def test_every_read_answers_the_same_as_its_own_address(self):
        together = self.ask(*READS)
        self.assertEqual(together.status_code, 200)
        self.assertEqual(together["Cache-Control"], "private, no-store")
        self.assertEqual(together.json().keys(), READS.keys())
        for name, answer in together.json().items():
            with self.subTest(name=name):
                alone = self.client.get(f"/api/v1/student/{name}/", secure=True)
                self.assertEqual((answer["status"], answer["data"]), (alone.status_code, alone.json()))
        self.assertEqual(together.json()["number"]["data"], {"student_number": self.student.student_number})

    def test_the_student_is_checked_once(self):
        self.ask("courses", "orders", "number")
        self.assertEqual(self.signed_in.call_count, 1)

    def test_one_read_that_fails_leaves_the_others_alone(self):
        with (
            patch("content.student_views.StudentOrdersView.get", side_effect=RuntimeError("private detail")),
            self.assertLogs("content.student_reads", "ERROR"),
        ):
            answers = self.ask("orders", "number").json()
        self.assertEqual(answers["orders"], {"status": 500, "data": None})
        self.assertEqual(answers["number"]["status"], 200)

    def test_only_the_listed_reads_can_be_asked_for(self):
        for names in ((), ("checkout",), ("number", "support")):
            with self.subTest(names=names):
                self.assertEqual(self.ask(*names).status_code, 400)

    def test_someone_who_is_not_signed_in_gets_nothing(self):
        self.signed_in.return_value = None
        answer = self.ask("number")
        self.assertEqual(answer.status_code, 401)
        self.assertNotContains(answer, self.student.student_number, status_code=401)
