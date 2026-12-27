import io
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook
from rest_framework.test import APITestCase

from . import student_curriculum
from .authentication import SupabaseStudentAuthentication
from .models import Course, CourseCategory, Enrollment, StudentRecord
from .student_views import _paid_enrollments
from .tasks import deliver_student_alerts
from .testing import REGISTRATION

TEACHER = {**REGISTRATION, "account_type": "teacher", "is_adult": True, "parent_name": "", "parent_email": ""}


def make_person(name, **fields):
    return StudentRecord.objects.create(
        supabase_user_id=uuid.uuid4(),
        email=f"{name}@example.test",
        first_name=name.title(),
        last_name="Fixture",
        curriculum="caps",
        academic_level="Grade 10",
        **fields,
    )


class TeacherAccountTests(APITestCase):
    def ask(self, name="student-number", *, email="teacher@example.test", metadata=TEACHER, data=None):
        payload = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, email)),
            "email": email,
            "email_confirmed_at": "2026-12-01T00:00:00Z",
            "user_metadata": metadata,
        }
        self.client.credentials(HTTP_AUTHORIZATION="Bearer synthetic")
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            if data is None:
                return self.client.get(reverse(name), secure=True)
            return self.client.post(reverse(name), data, format="json", secure=True)

    def test_a_teacher_gets_a_teacher_number_and_one_email(self):
        response = self.ask()
        teacher = StudentRecord.objects.get()
        self.assertRegex(teacher.student_number, r"^TCH-20\d\d-\d{5,}$")
        self.assertEqual(response.data, {"student_number": teacher.student_number, "is_teacher": True})
        deliver_student_alerts()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Your teacher number", mail.outbox[0].subject)
        self.assertIn(f"Your teacher number: {teacher.student_number}", mail.outbox[0].body)

    def test_a_teacher_moves_between_every_programme_as_often_as_they_like(self):
        self.ask()
        for curriculum, level in (
            ("ieb", "Grade 8"),
            ("caps", "Grade 12"),
            ("ncv", "NCV Level 2"),
            ("university", "University"),
            ("caps", "Grade 10"),
        ):
            wanted = {"curriculum": curriculum, "academic_level": level}
            self.assertEqual(self.ask("student-curriculum", data=wanted).status_code, 200)
            self.assertEqual(self.ask("student-curriculum").data, wanted)
        wrong = {"curriculum": "ncv", "academic_level": "Grade 10"}
        self.assertEqual(self.ask("student-curriculum", data=wrong).status_code, 400)

    def test_a_learner_cannot_become_a_teacher_or_change_grade(self):
        self.ask(metadata=REGISTRATION)
        self.assertFalse(self.ask(metadata=TEACHER).data["is_teacher"])
        other = {"curriculum": "ieb", "academic_level": "Grade 8"}
        self.assertEqual(self.ask("student-curriculum", metadata=TEACHER, data=other).status_code, 409)

    def test_a_teacher_is_not_asked_about_moving_up_a_grade(self):
        teacher = make_person("thandi", is_teacher=True, grade_year=2020)
        self.assertEqual(student_curriculum.new_year_choices(teacher), [])
        teacher.is_teacher = False
        self.assertEqual(student_curriculum.new_year_choices(teacher), ["Grade 11", "Grade 10"])


class TeacherCourseTests(TestCase):
    def test_a_teacher_may_take_a_course_of_any_grade_and_keeps_it(self):
        course = Course.objects.create(
            category=CourseCategory.objects.create(name="Algebra", slug="algebra"),
            title="Grade 9 algebra",
            slug="grade-9-algebra",
            curriculum="CAPS",
            academic_level="Grade 9",
            price="100.00",
        )
        for teacher, found in ((True, 1), (False, 0)):
            person = make_person(f"person-{found}", is_teacher=teacher)
            Enrollment.objects.create(student=person, course=course, status=Enrollment.Status.ACTIVE)
            self.assertEqual(student_curriculum.matching_courses(Course.objects.all(), person).count(), found)
            paid = Enrollment.objects.filter(student=person)
            with patch("content.student_views.verified_enrollments", return_value=paid):
                self.assertEqual(_paid_enrollments(person).count(), found)


class TeacherRegisterTests(TestCase):
    def setUp(self):
        owner = get_user_model().objects.create_superuser("owner", "owner@example.test", "synthetic-pass-1!")
        self.client.force_login(owner)
        self.learner, self.teacher = make_person("lerato"), make_person("thandi", is_teacher=True)

    def test_learners_and_teachers_have_a_register_each(self):
        for register, listed, hidden in (
            ("studentrecord", self.learner, self.teacher),
            ("schoolteacher", self.teacher, self.learner),
        ):
            with self.subTest(register=register):
                page = self.client.get(reverse(f"admin:content_{register}_changelist"), secure=True)
                self.assertContains(page, listed.student_number)
                self.assertNotContains(page, hidden.student_number)
                excel = self.client.get(reverse(f"admin:content_{register}_export"), secure=True)
                rows = list(load_workbook(io.BytesIO(excel.content)).active.values)
                self.assertEqual([row[0] for row in rows[1:]], [listed.student_number])
                record = reverse(f"admin:content_{register}_change", args=[listed.pk])
                self.assertEqual(self.client.get(record, secure=True).status_code, 200)

    def test_a_link_to_one_record_finds_a_teacher_too(self):
        record = reverse("admin:content_studentrecord_change", args=[self.teacher.pk])
        self.assertContains(self.client.get(record, secure=True), "school teacher")
