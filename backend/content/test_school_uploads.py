import io
import json
import re
from datetime import timedelta
from smtplib import SMTPRecipientsRefused, SMTPServerDisconnected
from unittest.mock import patch
from urllib.error import HTTPError

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook

from .authentication import SupabaseStudentAuthentication
from .models import StudentRecord
from .school_account_models import SchoolLearner
from .school_account_tasks import deliver_school_emails
from .services import school_accounts, school_uploads
from .test_school_accounts import SchoolCase

HEADINGS = ("First name", "Surname", "Email", "Curriculum", "Grade or level", "Class")
LERATO = ("Lerato", "Mokoena", "Lerato@example.test ", "CAPS", "Grade 10", "10B")
SIPHO = ("Sipho", "Dube", "sipho@example.test", "NCV", "Level 3", None)
PASSWORD = "Correct-horse-9"


def book(**sheets) -> bytes:
    made = Workbook()
    made.remove(made.active)
    for title, rows in sheets.items():
        sheet = made.create_sheet(title.replace("_", " "))
        for row in rows:
            sheet.append(row)
    file = io.BytesIO()
    made.save(file)
    return file.getvalue()


def refused(code, status=422):
    return HTTPError(
        "https://auth.example.test", status, "no", {}, io.BytesIO(json.dumps({"error_code": code}).encode())
    )


class ReadingTests(SimpleTestCase):
    def read(self, *rows, headings=HEADINGS):
        return school_uploads.read_learners("a.xlsx", book(Learners=[headings, *rows]))

    def problems(self, *rows, headings=HEADINGS):
        with self.assertRaises(school_uploads.UploadProblems) as caught:
            self.read(*rows, headings=headings)
        return caught.exception.problems

    def test_grades_are_understood_the_way_schools_write_them(self):
        for curriculum, typed, level in (
            ("caps", 10, "Grade 10"),
            ("IEB", "gr 8", "Grade 8"),
            ("CAPS", "Grade12", "Grade 12"),
            ("NC(V)", "Level 2", "NCV Level 2"),
            ("NCV", "L4", "NCV Level 4"),
            ("ncv", 3.0, "NCV Level 3"),
        ):
            with self.subTest(typed=typed):
                (row,) = self.read(("Lerato", "Mokoena", "l@example.test", curriculum, typed))
                self.assertEqual(row["academic_level"], level)

    def test_grades_we_do_not_serve_are_faults(self):
        for curriculum, typed in (
            ("CAPS", 7),
            ("IEB", 13),
            ("NCV", 10),
            ("NCV", 5),
            ("CAPS", "Level 9"),
            ("NCV", "Grade 3"),
        ):
            with self.subTest(typed=typed):
                self.assertEqual(len(self.problems(("Lerato", "Mokoena", "l@example.test", curriculum, typed))), 1)

    def test_a_sheet_for_each_grade_may_say_the_grade_in_its_name(self):
        short = ("Name", "Last name", "Email address")
        content = book(
            Notes=[("Anything",)],
            Grade_10_CAPS=[short, ("Lerato", "Mokoena", "l@example.test")],
            NCV_Level_2=[short, ("Sipho", "Dube", "s@example.test")],
        )
        rows = school_uploads.read_learners("a.xlsx", content)
        self.assertEqual(
            [(row["curriculum"], row["academic_level"]) for row in rows], [("caps", "Grade 10"), ("ncv", "NCV Level 2")]
        )

    def test_every_fault_is_named_with_its_row(self):
        problems = self.problems(LERATO, ("Ann", "", "none", "Cambridge", 10), (None,) * 6, LERATO)
        self.assertEqual(len(problems), 4)
        self.assertTrue(all("row 3" in problem for problem in problems[:3]))
        self.assertIn("row 5: lerato@example.test is also used in Learners, row 2", problems[3])

    def test_files_that_are_not_a_list_of_learners(self):
        self.assertIn("headings", self.problems(headings=("A", "B"))[0])
        self.assertIn("no learners", self.problems()[0])
        for name, content in (("a.xlsx", b"not a workbook"), ("a.csv", b"\x00\x01")):
            with self.assertRaises(school_uploads.UploadProblems):
                school_uploads.read_learners(name, content)

    def test_a_long_list_of_faults_is_cut(self):
        problems = self.problems(*(("Ann", "Dube", "none", "CAPS", 10) for _ in range(50)))
        self.assertEqual((len(problems), problems[-1]), (31, "There are 20 more faults like these."))

    def test_a_csv_file_with_semicolons_and_accents(self):
        text = "First name;Surname;Email;Curriculum;Grade or level\nZoë;Müller;z@example.test;IEB;Grade 9\n"
        (row,) = school_uploads.read_learners("A.CSV", text.encode("cp1252"))
        self.assertEqual((row["name"], row["academic_level"]), ("Zoë Müller", "Grade 9"))

    def test_our_own_sheet_can_be_filled_in_and_read(self):
        made = school_uploads.template("Hill High")
        sheet = made["Learners"]
        self.assertEqual([cell.value for cell in sheet[1]], ["School", *HEADINGS])
        self.assertEqual({row[0] for row in sheet.iter_rows(min_row=2, values_only=True)}, {"Hill High"})
        self.assertEqual(
            {str(rule.sqref)[0]: "CAPS" in rule.formula1 for rule in sheet.data_validations.dataValidation},
            {"E": True, "F": False},
        )
        for at, value in enumerate(LERATO, 2):
            sheet.cell(2, at, value)
        file = io.BytesIO()
        made.save(file)
        # Rows with only the school's name are not learners, and the same learner is read without that column.
        self.assertEqual(
            school_uploads.read_learners("a.xlsx", file.getvalue()),
            school_uploads.read_learners("a.xlsx", book(Learners=[HEADINGS, LERATO])),
        )


@override_settings(SUPABASE_URL="https://auth.example.test", SUPABASE_SECRET_KEY="synthetic")
class UploadTests(SchoolCase):
    def setUp(self):
        super().setUp()
        self.account = self.open_account()

    def upload(self, *rows, who="head", permission=True):
        file = SimpleUploadedFile("learners.xlsx", book(Learners=[HEADINGS, *rows]))
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer synthetic-{who}")
        payload = {"email": f"{who}@example.test", "email_confirmed_at": "2026-12-01T00:00:00Z"}
        payload["id"] = str(school_accounts.SchoolStaff.objects.get(email=payload["email"]).supabase_user_id)
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return self.client.post(
                reverse("school-upload"), {"file": file, "permission": permission}, format="multipart", secure=True
            )

    def rows(self, **query):
        return self.ask("head", "get", "school-learners", query).data["learners"]

    def link(self, message=-1):
        return re.search(r"/welcome/([\w-]+)", mail.outbox[message].body)[1]

    def welcome(self, token, method="get", data=None):
        self.client.credentials()
        return getattr(self.client, method)(reverse("student-welcome", args=[token]), data, format="json", secure=True)

    def choose(self, token, **changes):
        return self.welcome(token, "post", {"password": PASSWORD, "terms": True, **changes})

    def test_from_the_file_to_a_learner_with_the_number_from_the_email(self):
        reply = self.upload(LERATO, SIPHO)
        self.assertEqual((reply.status_code, reply.data), (200, {"learners": 2, "added": 2, "emails": 2}))
        self.assertFalse(StudentRecord.objects.exists())
        self.assertEqual(self.ask("head", "get", "school-account").data["counts"]["emails"], 2)
        deliver_school_emails()
        self.assertEqual([m.to for m in mail.outbox], [["lerato@example.test"], ["sipho@example.test"]])
        lerato, sipho = self.rows()
        self.assertEqual((lerato["invite"], lerato["level"], sipho["level"]), ("sent", "Grade 10", "NCV Level 3"))
        self.assertNotEqual(lerato["student_number"], sipho["student_number"])
        self.assertIn(lerato["student_number"], mail.outbox[0].body)
        token = self.link(0)
        self.assertFalse(SchoolLearner.objects.filter(invite_hash=token).exists())
        self.assertEqual(self.welcome(token).data["student_number"], lerato["student_number"])
        with patch.object(school_uploads, "urlopen") as sent:
            self.assertEqual(self.choose(token).data, {"email": "lerato@example.test"})
        body = json.loads(sent.call_args[0][0].data)
        self.assertEqual((body["password"], body["email_confirm"]), (PASSWORD, True))
        self.assertEqual(body["user_metadata"]["academic_level"], "Grade 10")
        self.assertEqual(self.welcome(token).status_code, 404)
        self.assertEqual(self.rows()[0]["invite"], "opened")

        self.assertEqual(self.learner("lerato", "get", "student-school-sharing").data[0]["status"], "waiting")
        student = StudentRecord.objects.get()
        self.assertEqual(student.student_number, lerato["student_number"])
        self.assertFalse(school_uploads.StudentRecord.objects.filter(email__endswith="reserved.invalid").exists())
        # The number was in the school's email, so it is not sent a second time.
        self.assertEqual(self.learner("other", "get", "student-school-sharing").status_code, 200)
        self.assertEqual(len(set(StudentRecord.objects.values_list("student_number", flat=True))), 2)

    def test_one_fault_saves_nothing(self):
        reply = self.upload(LERATO, ("Ann", "Dube", "none", "CAPS", 10))
        self.assertEqual((reply.status_code, len(reply.data["problems"])), (400, 1))
        self.assertEqual(self.upload(LERATO, permission=False).status_code, 400)
        self.assertFalse(SchoolLearner.objects.exists())

    def test_uploading_again_corrects_and_sends_no_second_email(self):
        self.upload(LERATO)
        number = self.rows()[0]["student_number"]
        deliver_school_emails()
        reply = self.upload((*LERATO[:4], "Grade 11", "11A"), SIPHO)
        self.assertEqual(reply.data, {"learners": 2, "added": 1, "emails": 1})
        row = self.rows()[0]
        self.assertEqual((row["level"], row["class_name"], row["student_number"]), ("Grade 11", "11A", number))

    def test_a_learner_with_an_account_signs_in_as_before(self):
        self.learner("lerato", "get", "student-school-sharing")
        self.upload(LERATO)
        deliver_school_emails()
        self.assertNotIn("/welcome/", mail.outbox[0].body)
        self.assertIn(StudentRecord.objects.get().student_number, mail.outbox[0].body)
        self.assertEqual(self.rows()[0]["student_number"], "")

    def test_only_managers_upload_and_only_where_it_is_switched_on(self):
        school_accounts.add_teacher(self.account, name="Thabo", email="thabo@example.test", role="teacher", levels=[])
        self.ask("thabo", "get", "school-account")
        self.assertEqual(self.upload(LERATO, who="thabo").status_code, 403)
        self.assertEqual(self.ask("thabo", "get", "school-upload-template").status_code, 403)
        with override_settings(SUPABASE_SECRET_KEY=""):
            self.assertFalse(self.ask("head", "get", "school-account").data["uploads"])
            self.assertEqual(self.upload(LERATO).status_code, 409)
        sheet = self.ask("head", "get", "school-upload-template")
        book = load_workbook(io.BytesIO(sheet.content))
        self.assertEqual(book.sheetnames, ["Learners", "How to fill in"])
        self.assertEqual(book["Learners"]["A2"].value, self.account.school.name)

    def test_the_day_has_a_limit_and_a_closed_school_sends_nothing(self):
        self.upload(LERATO, SIPHO)
        with override_settings(AMARIS_SCHOOL_EMAILS_PER_DAY=1):
            deliver_school_emails()
            deliver_school_emails()
        self.assertEqual(len(mail.outbox), 1)
        token = self.link()
        school_accounts.refuse(self.account)
        deliver_school_emails()
        self.assertEqual((len(mail.outbox), self.welcome(token).status_code), (1, 404))

    def test_a_wrong_address_is_reported_and_a_broken_mail_server_is_not_its_fault(self):
        self.upload(LERATO)
        with patch.object(mail.EmailMultiAlternatives, "send", side_effect=SMTPServerDisconnected):
            with self.assertRaises(SMTPServerDisconnected):
                deliver_school_emails()
        self.assertEqual(SchoolLearner.objects.get().invite_tries, 0)
        with patch.object(mail.EmailMultiAlternatives, "send", side_effect=SMTPRecipientsRefused({})):
            for _ in range(school_uploads.MAX_TRIES + 1):
                deliver_school_emails()
        (row,) = self.rows()
        self.assertEqual(row["invite"], "failed")
        self.assertEqual(self.ask("head", "post", "school-invite", None, row["id"]).status_code, 204)
        deliver_school_emails()
        self.assertEqual(self.rows()[0]["invite"], "sent")

    def test_a_new_email_stops_the_old_link_and_has_a_limit(self):
        self.upload(LERATO)
        pk = self.rows()[0]["id"]
        self.assertEqual(self.ask("head", "post", "school-invite", None, pk).status_code, 409)
        deliver_school_emails()
        old = self.link()
        for _ in range(school_uploads.MAX_EMAILS - 1):
            self.assertEqual(self.ask("head", "post", "school-invite", None, pk).status_code, 204)
            deliver_school_emails()
        self.assertEqual(self.welcome(old).status_code, 404)
        self.assertEqual(self.welcome(self.link()).status_code, 200)
        self.assertEqual(self.ask("head", "post", "school-invite", None, pk).status_code, 409)

    def test_a_link_ends_after_thirty_days(self):
        self.upload(LERATO)
        deliver_school_emails()
        SchoolLearner.objects.update(invited_at=timezone.now() - timedelta(days=31))
        self.assertEqual(self.welcome(self.link()).status_code, 404)
        self.assertEqual(self.choose(self.link()).status_code, 409)

    def test_weak_passwords_and_an_address_that_has_an_account(self):
        self.upload(LERATO)
        deliver_school_emails()
        token = self.link()
        self.assertEqual(self.choose(token, password="short").status_code, 400)
        self.assertEqual(self.choose(token, terms=False).status_code, 400)
        for code, status in (("weak_password", 422), ("anything", 500)):
            with patch.object(school_uploads, "urlopen", side_effect=refused(code, status)):
                reply = self.choose(token)
            self.assertEqual((reply.status_code, reply.data["exists"]), (409, False))
        with patch.object(school_uploads, "urlopen", side_effect=refused("email_exists")):
            self.assertTrue(self.choose(token).data["exists"])
        self.assertEqual(self.welcome(token).status_code, 404)

    def test_two_schools_give_a_learner_one_number(self):
        self.upload(LERATO)
        other = school_accounts.SchoolAccount.objects.create(
            school=school_accounts.School.objects.exclude(pk=self.school.pk).first(),
            applicant_id=self.account.pk and "00000000-0000-0000-0000-000000000009",
            applicant_email="x@example.test",
            applicant_name="X",
            join_code="other-code",
            status="approved",
        )
        school_uploads.upload(other, school_uploads.read_learners("a.xlsx", book(Learners=[HEADINGS, LERATO])))
        self.assertEqual(len(set(SchoolLearner.objects.values_list("student_number", flat=True))), 1)
