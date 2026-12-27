import uuid
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from . import school_views, student_curriculum
from .authentication import SupabaseStudentAuthentication
from .models import Course, CourseCategory, Enrollment, Payment, School, StudentRecord
from .school_list import load_schools, plain
from .student_views import _paid_enrollments
from .testing import REGISTRATION


class StudentCase(APITestCase):
    def as_student(self, method, name, data=None, **metadata):
        payload = {
            "id": str(uuid.UUID(int=7)),
            "email": "lerato@example.test",
            "email_confirmed_at": "2026-12-01T00:00:00Z",
            "user_metadata": {**REGISTRATION, **metadata},
        }
        self.client.credentials(HTTP_AUTHORIZATION="Bearer synthetic-school-token")
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return getattr(self.client, method)(reverse(name), data, format="json", secure=True)


class SchoolTests(StudentCase):
    def setUp(self):
        cache.clear()

    def names(self, query, province=""):
        return [school.name for school in school_views.find_schools(query, province)]

    def test_every_province_and_all_50_tvet_colleges_are_on_the_list(self):
        self.assertGreater(School.objects.count(), 11000)
        self.assertEqual(School.objects.values("province").distinct().count(), 9)
        self.assertEqual(School.objects.filter(sector="tvet").count(), 50)

    def test_loading_the_list_again_adds_nothing_and_keeps_hidden_schools_hidden(self):
        before = School.objects.count()
        School.objects.filter(code="tvet-boland").update(is_active=False, name="Old name")
        load_schools(School)
        college = School.objects.get(code="tvet-boland")
        self.assertEqual((School.objects.count(), college.is_active), (before, False))
        self.assertEqual(college.name, "Boland TVET College")

    def test_search_forgives_accents_signs_and_high_for_secondary(self):
        self.assertIn("Durbanville Hoërskool", self.names("durbanville HOERSKOOL"))
        self.assertIn("Baleni Secondary School", self.names("baleni high school"))
        self.assertIn("St John's College", self.names("st johns college"))
        self.assertEqual(self.names("false bay"), ["False Bay TVET College"])
        self.assertEqual(self.names("%_"), [])
        self.assertEqual(plain("Hoërskool D.F. Malan"), "hoerskool df malan")

    def test_a_school_in_the_students_province_comes_first(self):
        found = school_views.find_schools("st johns", "Eastern Cape")
        self.assertEqual(found[0].province, "Eastern Cape")

    def test_public_search_shows_only_name_and_place(self):
        response = self.client.get(reverse("school-search"), {"q": "false bay"}, secure=True)
        self.assertEqual(
            response.json(),
            [{"code": "tvet-false-bay", "name": "False Bay TVET College", "place": "Western Cape"}],
        )
        self.assertEqual(self.client.get(reverse("school-search"), {"q": "a"}, secure=True).status_code, 400)

    def test_registration_links_the_picked_school_and_a_made_up_code_is_ignored(self):
        self.as_student("get", "student-school", school_code="tvet-boland")
        student = StudentRecord.objects.get()
        self.assertEqual((student.school.code, student.institution), ("tvet-boland", "Boland TVET College"))
        student.delete()
        self.as_student("get", "student-school", school_code="no-such-school")
        student = StudentRecord.objects.get()
        self.assertEqual((student.school, student.institution), (None, "Soweto High"))

    def test_a_student_changes_school_or_types_one_that_is_not_listed(self):
        response = self.as_student("post", "student-school", {"name": "anything", "code": "tvet-boland"})
        self.assertEqual(response.data["name"], "Boland TVET College")
        response = self.as_student("post", "student-school", {"name": "New  Village School"})
        self.assertEqual(response.data, {"name": "New Village School", "code": "", "place": ""})
        self.assertEqual(self.as_student("post", "student-school", {"name": "x y", "code": "bad"}).status_code, 400)


class NewYearTests(StudentCase):
    def answer(self, level):
        return self.as_student("post", "student-new-year", {"academic_level": level})

    def in_year(self, year):
        return patch.object(student_curriculum, "school_year", return_value=year)

    def start(self, level="Grade 9", year=2026):
        with self.in_year(year):
            self.as_student("get", "student-curriculum", academic_level=level)
        return StudentRecord.objects.get()

    def test_the_question_waits_for_the_new_year_and_is_answered_once(self):
        student = self.start()
        with self.in_year(2026):
            self.assertEqual(student_curriculum.new_year_choices(student), [])
            self.assertFalse(student_curriculum.answer_new_year(student, "Grade 10"))
        with self.in_year(2027):
            self.assertEqual(student_curriculum.new_year_choices(student), ["Grade 10", "Grade 9"])
            for refused in ("Grade 12", "Grade 8", "NCV Level 2"):
                self.assertFalse(student_curriculum.answer_new_year(student, refused))
            self.assertEqual(self.answer("Grade 12").status_code, 409)
            response = self.answer("Grade 10")
            self.assertEqual((response.status_code, response.data["choices"]), (200, []))
            self.assertEqual(self.answer("Grade 11").status_code, 409)
        student.refresh_from_db()
        self.assertEqual((student.academic_level, student.grade_year), ("Grade 10", 2027))
        self.assertEqual(student.past_grades.get().academic_level, "Grade 9")

    def test_repeating_a_grade_is_an_answer_too(self):
        student = self.start()
        with self.in_year(2027):
            self.assertTrue(student_curriculum.answer_new_year(student, "Grade 9"))
            self.assertEqual(student_curriculum.new_year_choices(student), [])
        self.assertFalse(student.past_grades.exists())

    def test_the_last_grade_and_other_studies_are_not_asked(self):
        for curriculum, level in (("caps", "Grade 12"), ("ncv", "NCV Level 4"), ("university", "University")):
            self.assertIsNone(student_curriculum.next_level(curriculum, level))
        self.assertEqual(student_curriculum.next_level("ncv", "NCV Level 2"), "NCV Level 3")

    def test_the_school_year_follows_south_african_time(self):
        late = datetime(2026, 12, 31, 22, 30, tzinfo=ZoneInfo("UTC"))
        self.assertEqual(student_curriculum.school_year(late), 2027)

    def test_a_paid_course_stays_open_after_moving_up(self):
        student = self.start()
        course = Course.objects.create(
            category=CourseCategory.objects.create(name="Algebra", slug="algebra"),
            title="Grade 9 algebra",
            slug="grade-9-algebra",
            curriculum="CAPS",
            academic_level="Grade 9",
            price="100.00",
            status=Course.Status.PUBLISHED,
            is_published=True,
        )
        Enrollment.objects.create(student=student, course=course, status=Enrollment.Status.ACTIVE)
        with patch("content.student_views.verified_enrollments", return_value=Enrollment.objects.all()):
            self.assertEqual(_paid_enrollments(student).count(), 1)
            with self.in_year(2027):
                student_curriculum.answer_new_year(student, "Grade 10")
            self.assertEqual(_paid_enrollments(student).count(), 1)
            self.assertFalse(student_curriculum.matching_courses(Course.objects.all(), student).exists())
        self.assertFalse(Payment.objects.exists())


class SchoolAdminTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser("owner", "owner@example.test", "synthetic-pass-1!")
        self.client.force_login(user)
        self.school = School.objects.get(code="tvet-boland")
        self.student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="one@example.test",
            first_name="Lerato",
            last_name="Mokoena",
            curriculum="caps",
            academic_level="Grade 9",
            grade_year=2026,
            school=self.school,
            institution=self.school.name,
        )

    def test_schools_with_students_come_first_and_lead_to_those_students(self):
        page = self.client.get(reverse("admin:content_school_changelist"), secure=True)
        self.assertEqual(page.context["cl"].result_list[0], self.school)
        students = reverse("admin:content_studentrecord_changelist")
        self.assertContains(page, f"{students}?school__id__exact={self.school.pk}")
        listed = self.client.get(students, {"school__id__exact": self.school.pk}, secure=True)
        self.assertContains(listed, "one@example.test")
        listed = self.client.get(students, {"school_province": "none"}, secure=True)
        self.assertNotContains(listed, "one@example.test")

    def test_search_and_excel(self):
        page = self.client.get(reverse("admin:content_school_changelist"), {"q": "Hoërskool Eldoraigne"}, secure=True)
        self.assertEqual([s.name for s in page.context["cl"].result_list], ["Hoërskool Eldoraigne"])
        self.assertEqual(self.client.get(reverse("admin:content_studentrecord_export"), secure=True).status_code, 200)

    def test_staff_changing_a_grade_keeps_the_old_one(self):
        address = reverse("admin:content_studentrecord_change", args=[self.student.pk])
        form = self.client.get(address, secure=True).context["adminform"].form
        data = {name: form[name].value() for name in form.fields if form[name].value() not in (None, False)}
        for inline in ("past_grades", "enrollments", "payments"):
            data.update({f"{inline}-TOTAL_FORMS": 0, f"{inline}-INITIAL_FORMS": 0})
        data["academic_level"] = "Grade 10"
        response = self.client.post(address, data, secure=True)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["errors"])
        self.student.refresh_from_db()
        self.assertEqual(self.student.academic_level, "Grade 10")
        self.assertEqual(self.student.past_grades.get().academic_level, "Grade 9")


class VisitorLimitTests(APITestCase):
    def setUp(self):
        cache.clear()

    def read(self, **headers):
        return self.client.get(reverse("live-class-slots"), secure=True, **headers).status_code

    def test_the_websites_own_reads_are_not_counted_as_one_visitor(self):
        with patch("content.throttles.PublicReadThrottle.rate", "2/hour", create=True):
            self.assertEqual({self.read(REMOTE_ADDR="127.0.0.1") for _ in range(5)}, {200})
            visitor = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_FORWARDED_FOR": "203.0.113.9"}
            self.assertEqual([self.read(**visitor) for _ in range(3)], [200, 200, 429])
            # Making up an address in front of the real one does not dodge the limit.
            self.assertEqual(self.read(REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.9"), 429)
            self.assertEqual(self.read(REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="203.0.113.10"), 200)

    def test_one_school_may_send_many_enquiries_but_one_person_only_five(self):
        def send(email):
            data = {"name": "Lerato", "email": email, "subject": "Help", "message": "Which course is right for me?"}
            address = {"HTTP_X_FORWARDED_FOR": "203.0.113.9"}
            return self.client.post(reverse("enquiries-list"), data, format="json", secure=True, **address).status_code

        self.assertNotIn(429, {send(f"learner{n}@example.test") for n in range(12)})
        self.assertEqual([send("one@example.test") for _ in range(6)][-1], 429)
