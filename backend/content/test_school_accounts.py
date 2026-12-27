import io
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentAuthentication
from .models import Course, CourseCategory, Enrollment, School, StudentRecord
from .payment_models import StudentAlert
from .school_account_models import SchoolAccount, SchoolLearner, SchoolStaff
from .services import school_accounts
from .testing import REGISTRATION


class SchoolCase(APITestCase):
    """Everyone here is made up. Each person is found by the first part of their address."""

    def setUp(self):
        cache.clear()
        self.school = School.objects.get(name="Baleni Secondary School")

    def ask(self, who, method, name, data=None, *args, registered=False, **metadata):
        payload = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, who)),
            "email": f"{who}@example.test",
            "email_confirmed_at": "2026-12-01T00:00:00Z",
            "user_metadata": {**REGISTRATION, **metadata} if registered else {"first_name": who},
        }
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer synthetic-{who}")
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return getattr(self.client, method)(reverse(name, args=args), data, format="json", secure=True)

    def learner(self, who, method, name, data=None, **metadata):
        return self.ask(who, method, name, data, registered=True, first_name=who.title(), **metadata)

    def request_account(self, who="head", **changes):
        data = {
            "school_code": self.school.code,
            "name": "Nomsa Head",
            "position": "Principal",
            "phone": "039 000 0000",
            "permission": True,
        }
        return self.ask(who, "post", "school-apply", {**data, **changes})

    def open_account(self):
        self.request_account()
        account = SchoolAccount.objects.get()
        school_accounts.approve(account)
        account.refresh_from_db()
        return account

    def share(self, who, account, **metadata):
        reply = self.learner(
            who, "post", "student-school-sharing", {"code": account.join_code, "agrees": True}, **metadata
        )
        self.assertEqual(reply.status_code, 200, reply.data)
        return StudentRecord.objects.get(email=f"{who}@example.test")


class ApplyTests(SchoolCase):
    def test_an_account_opens_only_after_the_academy_approves_it(self):
        get_user_model().objects.create_superuser("boss", "boss@example.test", "x")
        self.assertEqual(self.ask("head", "get", "school-account").data, {"state": "none"})
        self.assertEqual(self.request_account().status_code, 201)
        self.assertEqual(self.ask("head", "get", "school-account").data["state"], "waiting")
        self.assertEqual(self.ask("head", "get", "school-learners").status_code, 403)
        self.assertEqual(StudentAlert.objects.get().recipient, "boss@example.test")
        school_accounts.approve(SchoolAccount.objects.get())
        state = self.ask("head", "get", "school-account").data
        self.assertEqual((state["state"], state["role"], state["school"]), ("open", "manager", self.school.name))
        self.assertTrue(StudentAlert.objects.filter(recipient="head@example.test", href="/school").exists())
        self.assertFalse(StudentRecord.objects.exists())

    def test_a_request_needs_a_listed_school_permission_and_a_telephone(self):
        self.assertEqual(self.request_account(school_code="made-up").status_code, 409)
        self.assertEqual(self.request_account(permission=False).status_code, 400)
        self.assertEqual(self.request_account(phone="none").status_code, 400)
        self.assertFalse(SchoolAccount.objects.exists())

    def test_one_person_waits_once_and_a_school_has_one_open_account(self):
        self.request_account()
        self.assertEqual(self.request_account().status_code, 409)
        self.request_account("other")
        first, second = SchoolAccount.objects.order_by("pk")
        school_accounts.approve(first)
        with self.assertRaises(school_accounts.SchoolAccountError):
            school_accounts.approve(second)
        self.assertIn("already has an account", str(self.request_account("third").data))

    def test_stopping_an_account_closes_it_for_everyone_at_once(self):
        account = self.open_account()
        self.share("lerato", account)
        school_accounts.refuse(account)
        self.assertEqual(self.ask("head", "get", "school-learners").status_code, 403)
        self.assertEqual(self.learner("lerato", "get", "student-school-sharing").data, [])

    def test_people_of_a_closed_school_can_start_again(self):
        account = self.open_account()
        school_accounts.add_teacher(account, name="Thabo", email="thabo@example.test", role="teacher", levels=[])
        school_accounts.refuse(account)
        self.assertEqual(self.request_account().status_code, 201)
        again = SchoolAccount.objects.get(status="waiting")
        school_accounts.approve(again)
        school_accounts.add_teacher(again, name="Thabo", email="thabo@example.test", role="teacher", levels=[])
        self.assertEqual(self.ask("head", "get", "school-account").data["state"], "open")
        self.assertEqual(SchoolStaff.objects.filter(account=again).count(), 2)


class LearnerTests(SchoolCase):
    def setUp(self):
        super().setUp()
        self.account = self.open_account()

    def add(self, *rows):
        return self.ask("head", "post", "school-learners", {"learners": list(rows)})

    def rows(self, who="head", **query):
        return self.ask(who, "get", "school-learners", query).data["learners"]

    def test_a_school_sees_nothing_until_the_learner_agrees_and_nothing_after_they_stop(self):
        self.learner("lerato", "get", "student-number")
        reply = self.add({"name": "L. Mokoena", "email": " Lerato@Example.test ", "class_name": "10B"})
        self.assertEqual(reply.data, {"added": 1, "updated": 0, "wrong": []})
        (row,) = self.rows()
        self.assertEqual((row["name"], row["status"], row["student_number"], row["level"]),
                         ("L. Mokoena", "waiting", "", ""))  # fmt: skip
        self.assertEqual(self.ask("head", "get", "school-learner", None, row["id"]).status_code, 404)

        (asked,) = self.learner("lerato", "get", "student-school-sharing").data
        self.assertEqual((asked["school"], asked["status"]), (self.school.name, "waiting"))
        self.learner("lerato", "post", "student-school-sharing", {"id": asked["id"], "agrees": True})
        (row,) = self.rows()
        self.assertEqual((row["name"][:6], row["status"], bool(row["student_number"])), ("Lerato", "agreed", True))
        self.assertEqual(self.ask("head", "get", "school-learner", None, row["id"]).status_code, 200)

        self.learner("lerato", "post", "student-school-sharing", {"id": asked["id"], "agrees": False})
        (row,) = self.rows()
        self.assertEqual((row["name"], row["status"], row["student_number"]), ("L. Mokoena", "stopped", ""))
        self.assertEqual(self.ask("head", "get", "school-learner", None, row["id"]).status_code, 404)
        self.add({"name": "L. Mokoena", "email": "lerato@example.test"})
        self.assertEqual(self.rows()[0]["status"], "stopped")

    def test_nobody_can_answer_for_another_learner(self):
        self.add({"name": "Lerato", "email": "lerato@example.test"})
        link = SchoolLearner.objects.get()
        reply = self.learner("sipho", "post", "student-school-sharing", {"id": link.pk, "agrees": True})
        self.assertEqual(reply.status_code, 409)
        link.refresh_from_db()
        self.assertEqual((link.status, link.student), ("waiting", None))

    def test_the_schools_link_shows_its_name_first_and_joins_after_the_learner_agrees(self):
        code = self.account.join_code
        typed = f"{code[:4].lower()}-{code[4:].lower()}"
        shown = self.learner("lerato", "get", "student-school-code", {"code": typed})
        self.assertEqual(shown.data["school"], self.school.name)
        self.assertFalse(SchoolLearner.objects.exists())
        self.share("lerato", self.account)
        self.share("lerato", self.account)
        (row,) = self.rows()
        self.assertEqual((row["status"], row["email"]), ("agreed", ""))
        self.ask("head", "post", "school-join-code")
        self.assertEqual(self.learner("sipho", "get", "student-school-code", {"code": code}).status_code, 404)

    def test_wrong_addresses_are_named_and_the_rest_are_added(self):
        reply = self.add(
            {"name": "A", "email": "a@example.test"},
            {"name": "Bongi", "email": ""},
            {"name": "C", "email": "not an address"},
            {"name": "A2", "email": "A@example.test"},
        )
        self.assertEqual(reply.data, {"added": 1, "updated": 0, "wrong": ["Bongi", "not an address"]})

    def test_another_school_sees_none_of_them(self):
        self.share("lerato", self.account)
        link = SchoolLearner.objects.get()
        self.school = School.objects.get(code="tvet-boland")
        self.request_account("rival")
        school_accounts.approve(SchoolAccount.objects.get(school=self.school))
        self.assertEqual(self.rows("rival"), [])
        self.assertEqual(self.ask("rival", "get", "school-learner", None, link.pk).status_code, 404)
        self.assertEqual(self.ask("rival", "delete", "school-learner", None, link.pk).status_code, 404)
        self.assertEqual(self.ask("stranger", "get", "school-learners").status_code, 403)
        self.client.credentials()
        self.assertEqual(self.client.get(reverse("school-learners"), secure=True).status_code, 401)

    def test_the_list_runs_from_the_lowest_grade_to_the_highest(self):
        self.add({"name": "Waiting", "email": "waiting@example.test", "class_name": "1A"})
        self.share("ten", self.account, academic_level="Grade 10")
        self.share("eight", self.account, academic_level="Grade 8")
        self.assertEqual([row["level"] for row in self.rows()], ["Grade 8", "Grade 10", ""])

    def test_progress_and_excel(self):
        student = self.share("lerato", self.account)
        self.add({"name": "=1+1", "email": "sipho@example.test"})
        course = Course.objects.create(
            title="Algebra", slug="algebra", price=100, category=CourseCategory.objects.create(name="CAPS", slug="caps")
        )
        Enrollment.objects.create(student=student, course=course, status="active", progress_percent=40)
        shared = next(row for row in self.rows() if row["status"] == "agreed")
        self.assertEqual((shared["progress"], shared["courses"], shared["mark"]), (40, 1, None))
        detail = self.ask("head", "get", "school-learner", None, shared["id"]).data
        self.assertEqual(detail["courses"][0]["progress"], 40)
        self.assertEqual(self.ask("head", "get", "school-account").data["counts"]["progress"], 40)
        reply = self.ask("head", "get", "school-learners-excel")
        sheet = load_workbook(io.BytesIO(reply.content)).active
        names = {row[0].value: row[0].data_type for row in sheet.iter_rows(min_row=2)}
        self.assertEqual(names["=1+1"], "s")
        self.assertNotIn("example.test", str([cell.value for row in sheet.iter_rows() for cell in row]))
        with self.assertNumQueries(6):
            self.rows()

    def test_removing_a_learner_keeps_their_own_account(self):
        self.share("lerato", self.account)
        link = SchoolLearner.objects.get()
        self.assertEqual(self.ask("head", "delete", "school-learner", None, link.pk).status_code, 204)
        self.assertTrue(StudentRecord.objects.filter(email="lerato@example.test", is_active=True).exists())


class TeacherTests(SchoolCase):
    def setUp(self):
        super().setUp()
        self.account = self.open_account()

    def add(self, **changes):
        data = {"name": "Thabo Teacher", "email": "thabo@example.test", "role": "teacher", "levels": ["Grade 10"]}
        return self.ask("head", "post", "school-staff", {**data, **changes})

    def test_a_teacher_sees_only_their_grades_and_changes_nothing(self):
        self.assertEqual(self.add().status_code, 201)
        self.assertTrue(StudentAlert.objects.filter(recipient="thabo@example.test").exists())
        self.share("lerato", self.account, curriculum="caps", academic_level="Grade 10")
        self.share("sipho", self.account, curriculum="caps", academic_level="Grade 12")
        school_accounts.add_learners(self.account, [{"name": "Waiting", "email": "waiting@example.test"}])
        seen = self.ask("thabo", "get", "school-learners").data["learners"]
        self.assertEqual([row["level"] for row in seen], ["Grade 10"])
        hidden = SchoolLearner.objects.get(email="sipho@example.test")
        self.assertEqual(self.ask("thabo", "get", "school-learner", None, hidden.pk).status_code, 404)
        self.assertNotIn("join_code", self.ask("thabo", "get", "school-account").data)
        for method, name, args in (
            ("post", "school-learners", ()),
            ("post", "school-join-code", ()),
            ("get", "school-staff", ()),
            ("delete", "school-learner", (seen[0]["id"],)),
        ):
            data = {"learners": [{"email": "x@example.test"}]} if name == "school-learners" else None
            self.assertEqual(self.ask("thabo", method, name, data, *args).status_code, 403, name)

    def test_the_first_sign_in_keeps_the_place_even_if_the_address_changes_hands(self):
        self.add()
        self.ask("thabo", "get", "school-account")
        SchoolStaff.objects.filter(email="thabo@example.test").update(supabase_user_id=uuid.uuid4())
        self.assertEqual(self.ask("thabo", "get", "school-account").data["state"], "none")

    def test_removing_a_teacher_ends_their_access_and_a_manager_cannot_remove_themselves(self):
        self.add()
        teacher = SchoolStaff.objects.get(role="teacher")
        manager = SchoolStaff.objects.get(role="manager")
        self.assertEqual(self.add().status_code, 409)
        self.assertEqual(self.ask("head", "delete", "school-staff-member", None, manager.pk).status_code, 409)
        self.assertEqual(self.ask("head", "delete", "school-staff-member", None, teacher.pk).status_code, 204)
        self.assertEqual(self.ask("thabo", "get", "school-learners").status_code, 403)


class SchoolAccountAdminTests(TestCase):
    def test_staff_approve_and_stop_from_the_list(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "boss@example.test", "x"))
        school = School.objects.get(name="Baleni Secondary School")
        account = SchoolAccount.objects.create(
            school=school,
            applicant_id=uuid.uuid4(),
            applicant_name="Nomsa Head",
            applicant_email="head@example.test",
            applicant_position="Principal",
            phone="039 000 0000",
        )
        page = reverse("admin:content_schoolaccount_changelist")
        self.assertContains(self.client.get(page, {"q": "baleni"}, secure=True), "Nomsa Head")
        for action, status in (("approve_accounts", "approved"), ("refuse_accounts", "stopped")):
            self.client.post(page, {"action": action, "_selected_action": [account.pk]}, secure=True)
            account.refresh_from_db()
            self.assertEqual(account.status, status)
        change = reverse("admin:content_schoolaccount_change", args=[account.pk])
        self.assertContains(self.client.get(change, secure=True), "head@example.test")
