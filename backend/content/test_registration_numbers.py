import io
import json
import uuid
from importlib import import_module
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.db import DatabaseError, connection
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentAuthentication
from .models import StudentRecord, TutorRecord
from .payment_models import StudentAlert
from .tasks import deliver_student_alerts
from .testing import REGISTRATION


def make_student(email, **fields):
    return StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email=email, **fields)


def make_tutor(username, **fields):
    fields.setdefault("email", f"{username}@example.test")
    tutor = get_user_model().objects.create_user(username, **fields)
    tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
    return tutor


class StudentNumberTests(APITestCase):
    def open_website(self, email="new@example.test", *, verified=True, **metadata):
        payload = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, email)),
            "email": email,
            "email_confirmed_at": "2026-12-01T00:00:00Z" if verified else None,
            "user_metadata": {**REGISTRATION, **metadata},
        }
        self.client.credentials(HTTP_AUTHORIZATION="Bearer synthetic")
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return self.client.get(reverse("student-number"), secure=True)

    def test_nobody_new_is_registered_until_every_detail_is_there(self):
        for field in REGISTRATION:
            with self.subTest(missing=field):
                response = self.open_website(**{field: ""})
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.data["detail"].code, "registration_incomplete")
        for number in ("-------", "12345", "07100000ab", "0" * 16):
            with self.subTest(number=number):
                self.assertEqual(self.open_website(mobile=number).status_code, 403)
        self.assertEqual(self.open_website(academic_level="NCV Level 2").status_code, 403)
        self.assertFalse(StudentRecord.objects.exists())
        self.assertFalse(StudentAlert.objects.exists())

        self.assertEqual(self.open_website().status_code, 200)
        self.assertEqual(StudentRecord.objects.count(), 1)

    def test_a_student_registered_before_the_rule_keeps_access_and_gains_missing_details(self):
        self.open_website()
        StudentRecord.objects.update(mobile="", institution="")
        self.assertEqual(self.open_website(mobile="", city="").status_code, 200)
        self.assertEqual(StudentRecord.objects.get().mobile, "")
        self.open_website()
        self.assertEqual(StudentRecord.objects.get().mobile, REGISTRATION["mobile"])

    @override_settings(SUPABASE_URL="https://auth.example.test", SUPABASE_PUBLISHABLE_KEY="synthetic")
    def test_completed_details_count_at_once_not_after_the_sign_in_cache_expires(self):
        cache.clear()
        account = {"id": str(uuid.uuid4()), "email": "google@example.test", "email_confirmed_at": "2026-12-01"}
        self.client.credentials(HTTP_AUTHORIZATION="Bearer synthetic-google")
        for metadata, status in (({"full_name": "Lerato Mokoena"}, 403), (REGISTRATION, 200)):
            answer = json.dumps({**account, "user_metadata": metadata}).encode()
            with patch("content.authentication.urlopen") as auth_server:
                auth_server.return_value.__enter__.return_value.read.return_value = answer
                self.assertEqual(self.client.get(reverse("student-number"), secure=True).status_code, status)

    def test_a_new_student_gets_a_number_and_one_email_with_it(self):
        response = self.open_website(mobile="+27 82 000 0000", institution="Soweto High")
        student = StudentRecord.objects.get()
        self.assertRegex(student.student_number, r"^STU-20\d\d-\d{5,}$")
        self.assertEqual(
            response.data, {"student_number": student.student_number, "is_teacher": False, "teaching": None}
        )
        self.assertEqual((student.mobile, student.institution), ("+27 82 000 0000", "Soweto High"))

        self.open_website()
        deliver_student_alerts()
        deliver_student_alerts()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["new@example.test"])
        self.assertIn(student.student_number, mail.outbox[0].body)
        student.refresh_from_db()
        self.assertEqual(
            self.open_website().data, {"student_number": student.student_number, "is_teacher": False, "teaching": None}
        )

    def test_nobody_gets_a_number_before_their_email_is_verified(self):
        self.assertEqual(self.open_website(verified=False).status_code, 401)
        self.assertFalse(StudentRecord.objects.exists())
        self.assertFalse(StudentAlert.objects.exists())

    def test_numbers_are_different_and_a_deleted_one_is_not_used_again(self):
        first, second = make_student("a@example.test"), make_student("b@example.test")
        self.assertNotEqual(first.student_number, second.student_number)
        old = second.student_number
        second.delete()
        self.assertNotEqual(make_student("c@example.test").student_number, old)

    def test_a_contact_number_on_file_is_kept(self):
        self.open_website(mobile="0820000000")
        self.open_website(mobile="0111111111")
        self.assertEqual(StudentRecord.objects.get().mobile, "0820000000")

    def test_a_student_saved_without_a_number_is_numbered_and_told(self):
        student = make_student("old-copy@example.test")
        StudentRecord.objects.filter(pk=student.pk).update(student_number=None)
        deliver_student_alerts()
        self.assertEqual(StudentRecord.objects.get().student_number, student.student_number)
        self.assertEqual(len(mail.outbox), 1)


class TutorNumberTests(TestCase):
    def test_an_approved_tutor_gets_a_number_and_one_email(self):
        get_user_model().objects.create_user("clerk", email="clerk@example.test")
        make_tutor("thabo", first_name="Thabo", last_name="Nkosi")
        deliver_student_alerts()
        deliver_student_alerts()
        record = TutorRecord.objects.get()
        self.assertRegex(record.tutor_number, r"^TUT-20\d\d-\d{5,}$")
        self.assertEqual(record.name, "Thabo Nkosi")
        self.assertEqual([m.to for m in mail.outbox], [["thabo@example.test"]])
        self.assertIn(record.tutor_number, mail.outbox[0].body)

    def test_leaving_and_returning_keeps_the_same_number(self):
        tutor = make_tutor("thabo")
        deliver_student_alerts()
        number = TutorRecord.objects.get().tutor_number
        tutor.groups.clear()
        deliver_student_alerts()
        self.assertIsNotNone(TutorRecord.objects.get().left_at)
        tutor.groups.add(Group.objects.get(name="Tutors"))
        deliver_student_alerts()
        record = TutorRecord.objects.get()
        self.assertIsNone(record.left_at)
        self.assertEqual(record.tutor_number, number)
        self.assertEqual(len(mail.outbox), 1)

        tutor.delete()
        deliver_student_alerts()
        record.refresh_from_db()
        self.assertIsNotNone(record.left_at)
        self.assertEqual((record.name, record.email), ("thabo", "thabo@example.test"))

    def test_a_tutor_without_an_address_is_emailed_once_it_is_added(self):
        tutor = make_tutor("thabo", email="")
        deliver_student_alerts()
        self.assertEqual(len(mail.outbox), 0)
        tutor.email = "thabo@example.test"
        tutor.save()
        deliver_student_alerts()
        self.assertEqual([m.to for m in mail.outbox], [["thabo@example.test"]])

    def test_a_register_fault_does_not_hold_back_other_messages(self):
        StudentAlert.objects.create(key="x", category="payment", title="Paid", message="m", recipient="s@example.test")
        with (
            patch("content.tasks.update_register", side_effect=DatabaseError),
            self.assertLogs("content.tasks", "ERROR"),
        ):
            deliver_student_alerts()
        self.assertEqual(len(mail.outbox), 1)


class ExistingPeopleTests(TestCase):
    def test_they_are_numbered_but_not_emailed(self):
        student = make_student("early@example.test")
        StudentRecord.objects.update(student_number=None)
        tutor = make_tutor("early-tutor")
        migration = import_module("content.migrations.0066_number_existing_people")
        with connection.schema_editor() as editor:
            migration.number_existing_people(apps, editor)
        self.assertEqual(StudentRecord.objects.get().student_number, student.student_number)
        self.assertRegex(TutorRecord.objects.get(tutor=tutor).tutor_number, r"^TUT-")
        deliver_student_alerts()
        self.assertEqual(len(mail.outbox), 0)


class RegisterAdminTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("boss", "boss@example.test", "pw")
        self.client.force_login(self.admin)
        self.student = make_student("lerato@example.test", first_name="=HYPERLINK(1)", last_name="Mokoena")
        self.other = make_student("sipho@example.test", first_name="Sipho", is_active=False)
        make_tutor("thabo", first_name="Thabo")
        deliver_student_alerts()
        mail.outbox.clear()

    def test_the_registers_show_and_find_people_by_number(self):
        page = self.client.get(
            reverse("admin:content_studentrecord_changelist"), {"q": self.student.student_number}, secure=True
        )
        self.assertContains(page, self.student.student_number)
        self.assertNotContains(page, self.other.student_number)
        self.assertContains(page, reverse("admin:content_studentrecord_export"))
        record = TutorRecord.objects.get()
        page = self.client.get(reverse("admin:content_tutorrecord_changelist"), secure=True)
        self.assertContains(page, record.tutor_number)
        self.assertContains(page, "Working for us")
        page = self.client.get(reverse("admin:content_tutorrecord_change", args=[record.pk]), secure=True)
        self.assertContains(page, record.tutor_number)

    def test_the_excel_file_follows_the_filter_and_keeps_names_as_text(self):
        url = reverse("admin:content_studentrecord_export")
        response = self.client.get(url, {"is_active__exact": "1"}, secure=True)
        sheet = load_workbook(io.BytesIO(response.content)).active
        rows = list(sheet.iter_rows(min_row=2))
        self.assertEqual([row[0].value for row in rows], [self.student.student_number])
        self.assertEqual((rows[0][1].value, rows[0][1].data_type), ("=HYPERLINK(1)", "s"))
        response = self.client.get(reverse("admin:content_tutorrecord_export"), secure=True)
        self.assertEqual(load_workbook(io.BytesIO(response.content)).active["B2"].value, "Thabo")

    def test_staff_without_permission_cannot_download(self):
        clerk = get_user_model().objects.create_user("clerk", password="pw", is_staff=True)
        self.client.force_login(clerk)
        self.assertEqual(self.client.get(reverse("admin:content_studentrecord_export"), secure=True).status_code, 403)

    def test_staff_can_send_a_number_again(self):
        url = reverse("admin:content_studentrecord_changelist")
        for _ in range(2):
            data = {"action": "email_numbers", "_selected_action": [self.student.pk]}
            self.client.post(url, data, secure=True)
            deliver_student_alerts()
        self.assertEqual([m.to for m in mail.outbox], [["lerato@example.test"]] * 2)
        self.assertEqual(StudentAlert.objects.filter(category="registration", student=None).count(), 2)
