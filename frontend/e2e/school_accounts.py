"""A school opens an account, a learner agrees to share, and a teacher follows them. Everyone is made up.

It uses the built website, Django with a temporary database and the local sign-in of student_dashboard_speed.py.
"""

import copy
import email.policy
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from openpyxl import Workbook, load_workbook
from playwright.sync_api import expect, sync_playwright

import student_dashboard_speed as fixture
from student_curriculum_scope import API, AUTH, KEY, ORIGIN, ROOT, launch, wait_http

PICTURES = os.getenv("SCHOOL_PICTURES", "")
SEED = r"""
import random, uuid
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.utils import timezone
from content.models import *
from content.school_account_models import SchoolAccount, SchoolLearner
from content.services.school_accounts import approve
from content.student_page_models import StudentPageView
from content.tutor_academic_models import TutorAcademicRecord
approve(SchoolAccount.objects.get())
account, now, pick = SchoolAccount.objects.get(), timezone.now(), random.Random(7)
tutor = get_user_model().objects.create_user("tutor", first_name="Naledi", last_name="Tutor")
course = Course.objects.create(category=CourseCategory.objects.create(name="Maths", slug="maths"),
                               title="Algebra and functions", slug="algebra", price=100)
names = ["Amahle Khumalo", "Bongani Sithole", "Chantel Jacobs", "Dineo Molefe", "Ethan Naidoo", "Farah Patel",
         "Gift Mahlangu", "Hannah Botha", "Itumeleng Moeti", "Johan Venter", "Kagiso Phiri", "Lindiwe Zulu"]
for n, full in enumerate(names):
    first, last = full.split()
    student = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email=f"made-up-{n}@example.test",
        first_name=first, last_name=last, curriculum="caps", academic_level=f"Grade {8 + n % 5}")
    StudentRecord.objects.filter(pk=student.pk).update(student_number=f"STU-2026-{900 + n:05}")
    SchoolLearner.objects.create(account=account, email=student.email, student=student, status="agreed",
                                 class_name=f"{8 + n % 5}A", added_by_school=False, name=full)
    Enrollment.objects.create(student=student, course=course, status="active", progress_percent=pick.randint(10, 95))
    StudentPageView.objects.create(student=student, page="dashboard", opened_at=now - timedelta(days=n),
                                   last_seen_at=now - timedelta(days=n))
    for week in range(3):
        start = now - timedelta(days=7 * week + 1, hours=n)
        slot = TutorAvailabilitySlot.objects.create(tutor=tutor, programme="caps", subject="mathematics", requested=True,
            level=student.academic_level, starts_at=start, ends_at=start + timedelta(hours=1),
            zoom_join_url="https://zoom.example.test/1")
        key = uuid.uuid4().hex
        booking = LiveClassBooking.objects.create(reference=key, idempotency_key=key, student=student, slot=slot,
            programme="caps", subject="mathematics", level=student.academic_level, status="completed",
            topic=("Functions", "Factorising", "Exponents")[week])
        came = pick.random() > .15
        TutorAcademicRecord.objects.create(booking=booking, recorded_by=tutor, attendance="attended" if came else "missed",
            homework="submitted" if came else "assigned", score=pick.randint(45, 95) if came else None)
"""


TUTORS = r"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from content.models import TutorTeachingScope
from content.payment_models import StudentAlert
from content.school_account_tasks import assign_school_tutors
from content.services.registration import update_register
tutors, _ = Group.objects.get_or_create(name="Tutors")
people = {"tutor": ("Naledi", "Tutor", 10, 11), "second": ("Sizwe", "Made-up", 8, 9), "third": ("Aisha", "Fixture", 12)}
for name, (first, last, *grades) in people.items():
    user, _ = get_user_model().objects.get_or_create(username=name, defaults={"first_name": first, "last_name": last})
    tutors.user_set.add(user)
    for grade in grades:
        TutorTeachingScope.objects.create(tutor=user, curriculum="caps", level=f"Grade {grade}")
update_register()
assign_school_tutors()
assert StudentAlert.objects.get(key__startswith="school-tutors:").recipient == "head@example.test"
"""
SECRET = "synthetic-secret-key"
PASSWORD = "Made-up-password-1"


def add_person(who, number, details):
    """Someone who can sign in and gave no more than these details."""
    session = copy.deepcopy(fixture.SESSIONS["other"])
    head, _, _ = session["access_token"].split(".")
    user = session["user"]
    user.update(id=f"00000000-0000-4000-8000-00000000020{number}", email=f"{who}@example.test", user_metadata=details)
    claims = {"sub": user["id"], "iat": session["expires_at"] - 3600, "exp": session["expires_at"], "email": user["email"],
              "aud": "authenticated", "iss": AUTH + "/auth/v1", "role": "authenticated"}
    body = f"{head}.{fixture.b64(json.dumps(claims).encode())}"
    signed = fixture.hmac.new(b"dashboard-local-fixture-only", body.encode(), fixture.hashlib.sha256).digest()
    session["access_token"] = f"{body}.{fixture.b64(signed)}"
    fixture.SESSIONS[who] = session


class SignInServer(fixture.FixtureServer):
    """Supabase's calls to make an account with the secret key, and to sign in with its password."""

    passwords = {}

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/auth/v1/admin/users":
            assert self.headers["apikey"] == SECRET and body["email_confirm"] is True
            who = body["email"].split("@")[0]
            if who in fixture.SESSIONS:
                return self.respond({"error_code": "email_exists"}, 422)
            add_person(who, 3, body["user_metadata"])
            self.passwords[body["email"]] = body["password"]
            return self.respond(fixture.SESSIONS[who]["user"])
        if self.path == "/auth/v1/token?grant_type=password" and self.passwords.get(body["email"]) == body["password"]:
            return self.respond(fixture.SESSIONS[body["email"].split("@")[0]])
        return self.respond({}, 400)


def excel(*rows, sheet=None):
    book = load_workbook(io.BytesIO(sheet)) if sheet else Workbook()
    for number, row in enumerate(rows, 2 if sheet else 1):
        for column, value in enumerate(row, 2 if sheet else 1):  # Our own sheet starts with the school's name.
            book.worksheets[0].cell(number, column, value)
    file = io.BytesIO()
    book.save(file)
    return {"name": "learners.xlsx", "mimeType": "application/octet-stream", "buffer": file.getvalue()}


def uploads(head, head_context, person, django, mailbox):
    """The school uploads its learners, and one of them opens an account from the email."""
    template = head_context.request.get(ORIGIN + "/api/school-learners/template")
    assert template.status == 200
    sheet = template.body()
    assert load_workbook(io.BytesIO(sheet))["Learners"]["A2"].value
    names = ["Zanele Radebe", "Yusuf Adams", "Xolani Ngcobo", "Wendy Smit"]
    scopes = [("CAPS", "Grade 10"), ("IEB", 11), ("NCV", "Level 2"), ("CAPS", "Grade 8")]
    rows = [(*name.split(), f"{name.split()[0].lower()}@example.test", *scope, "A")
            for name, scope in zip(names, scopes, strict=True)]
    head.goto(ORIGIN + "/school")
    file = head.get_by_label("Your filled-in Excel file")
    send = head.get_by_role("button", name="Upload and email the learners")
    file.set_input_files(excel(*rows, ("Ann", "Nel", "no address", "CAPS", "Grade 5"), sheet=sheet))
    head.locator('form:has([name="file"]) [name="permission"]').check()
    send.click()
    faults = head.get_by_role("alert").filter(has_text="Nothing was saved or emailed")
    expect(faults).to_contain_text("Learners, row 6: write a grade from Grade 8 to Grade 12.")
    picture(head, "upload-faults", full=False)
    file.set_input_files(excel(*rows, sheet=sheet))
    send.click()
    expect(head.get_by_role("status").filter(has_text="4 learners are on your list, 4 of them new.")).to_be_visible()
    expect(head.get_by_text("4 emails are waiting to go out.")).to_be_visible()
    fixture.layout_fits(head)
    picture(head, "upload-done", full=False)
    django("from content.school_account_tasks import deliver_school_emails; deliver_school_emails()")
    letters = [email.message_from_bytes(path.read_bytes(), policy=email.policy.default) for path in Path(mailbox).iterdir()]
    letter = next(item for item in letters if item["To"] == "zanele@example.test")
    text = letter.get_body(("plain",)).get_content()
    link = re.search(r"http\S+/welcome/[\w-]+", text)[0]
    number = re.search(r"STU-\d{4}-\d{5}", text)[0]
    if PICTURES:
        Path(PICTURES, "learner-email.html").write_text(letter.get_body(("html",)).get_content())
    head.goto(ORIGIN + "/school?status=waiting")
    expect(head.get_by_text("Emailed, has not opened the account yet")).to_have_count(4)
    picture(head, "upload-list")

    # The website gives each grade its tutors, and tells the school who they are.
    django(TUTORS)
    head.get_by_role("link", name="Tutors", exact=True).click()
    expect(head.get_by_role("heading", name="Your Amaris tutors")).to_be_visible()
    expect(head.get_by_text("Naledi Tutor")).to_have_count(2)
    expect(head.get_by_text("We are still finding a tutor for this grade.").first).to_be_visible()
    fixture.layout_fits(head)
    picture(head, "school-tutors")

    # On a slow phone the learner may answer before the scripts have loaded.
    context = head_context.browser.new_context(java_script_enabled=False, viewport={"width": 390, "height": 844})
    page = context.new_page()
    page.goto(link)
    page.get_by_label("Choose a password").fill(PASSWORD)
    page.get_by_label("Type the password again").fill(PASSWORD + "x")
    page.locator('[name="terms"]').check(force=True)
    page.get_by_role("button", name="Open my account").click(force=True)
    expect(page.get_by_text("The two passwords are not the same.")).to_be_visible()
    context.close()

    context, page = person("nobody", 390, 844, signed=False)
    page.goto(link)
    expect(page.get_by_role("heading", name="Welcome, Zanele")).to_be_visible()
    expect(page.get_by_text(number)).to_be_visible()
    fixture.layout_fits(page)
    picture(page, "welcome-phone", full=False)
    page.get_by_label("Choose a password").fill(PASSWORD)
    page.get_by_label("Type the password again").fill(PASSWORD + "x")
    page.locator('[name="terms"]').check()
    page.get_by_role("button", name="Open my account").click()
    expect(page.get_by_text("The two passwords are not the same.")).to_be_visible()
    page.get_by_label("Choose a password").fill(PASSWORD)
    page.get_by_label("Type the password again").fill(PASSWORD)
    page.locator('[name="terms"]').check()
    page.get_by_role("button", name="Open my account").click()
    page.wait_for_url("**/account/complete-profile**")
    expect(page.get_by_role("heading", name="Complete your registration")).to_be_visible()
    # The school gave the grade and the name of the school, so only the rest is asked.
    expect(page.locator('[name="mobile"]')).to_be_visible()
    expect(page.locator('[name="institution"], [name="curriculum"]')).to_have_count(0)
    fixture.layout_fits(page)
    picture(page, "welcome-details-phone", full=False)
    # They finish, and get the number from the email. The details page has its own test.
    fixture.SESSIONS["zanele"]["user"]["user_metadata"] |= {
        name: value for name, value in fixture.SESSIONS["other"]["user"]["user_metadata"].items()
        if name in ("mobile", "country", "province", "city", "is_adult", "parent_name", "parent_email")}
    page.goto(ORIGIN + "/dashboard")
    expect(page.get_by_text(number).first).to_be_visible()
    expect(page.get_by_role("heading", name="Share your progress with Baleni Secondary School?")).to_be_visible()
    page.goto(link)
    expect(page.get_by_role("heading", name="This link does not work any more")).to_be_visible()
    context.close()


def add_people():
    """Two people without any student details: the head of a school and a teacher."""
    for who, first, number in (("head", "Nomsa", 1), ("teacher", "Thabo", 2)):
        add_person(who, number, {"first_name": first, "last_name": "Fixture"})


def picture(page, name, full=True):
    if PICTURES:
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(Path(PICTURES, f"{name}.png")), full_page=full)


def journey(browser, django, mailbox):
    def person(who, width=1280, height=900, signed=True):
        context = fixture.signed_context(browser, ORIGIN, width, height, who=who, signed=signed)
        return context, context.new_page()

    # Anyone can read about it. The school's pages need a sign-in.
    context, page = person("head", 390, 844, signed=False)
    page.goto(ORIGIN + "/schools")
    fixture.layout_fits(page)
    picture(page, "schools-phone")
    page.get_by_role("link", name="Open a school account").click()
    expect(page.get_by_role("heading", name="Create your school sign-in")).to_be_visible()
    fixture.layout_fits(page)
    page.goto(ORIGIN + "/school")
    page.wait_for_url("**/login?next=%2Fschool")
    context.close()

    # The head of the school asks for an account and waits.
    head_context, head = person("head")
    head.goto(ORIGIN + "/school")
    head.locator('[name="institution"]').press_sequentially("baleni high")
    head.get_by_role("option").filter(has=head.get_by_text("Baleni Secondary School", exact=True)).click()
    head.get_by_label("Your full name").fill("Nomsa Fixture")
    head.get_by_label("Your position").fill("Principal")
    head.locator('[name="phone"]').fill("039 000 0000")
    head.locator('[name="permission"]').check()
    picture(head, "school-request")
    head.get_by_role("button", name="Ask for an account").click()
    expect(head.get_by_role("heading", name="We are checking your request")).to_be_visible()

    django(SEED)

    # Approved: a list with one good and one wrong line, and a teacher for Grade 12 only.
    head.goto(ORIGIN + "/school")
    expect(head.get_by_role("heading", name="Your learners", exact=True)).to_be_visible()
    head.get_by_label("Or paste a list").fill("Name\tEmail\tClass\nRiley F\towner@example.test\t12A\nNo Address\t\t12A")
    head.get_by_role("button", name="Add learners").click()
    expect(head.get_by_role("status").filter(has_text="1 added.")).to_contain_text("1 without a correct email address")
    expect(head.get_by_text("Has not answered yet").first).to_be_visible()
    link = head.get_by_label("Link for learners").input_value()
    head.goto(ORIGIN + "/school/people")
    head.get_by_label("Full name").fill("Thabo Fixture")
    head.get_by_label("Email address").fill("teacher@example.test")
    head.get_by_label("Grade 12").check()
    head.get_by_role("button", name="Add teacher").click()
    expect(head.get_by_text("Teacher: sees Grade 12")).to_be_visible()
    fixture.layout_fits(head)
    picture(head, "school-teachers")

    teacher_context, teacher = person("teacher", 390, 844)
    teacher.goto(ORIGIN + "/school")
    expect(teacher.get_by_text("Kagiso Phiri")).to_have_count(0)
    expect(teacher.get_by_text("Ethan Naidoo")).to_be_visible()
    expect(teacher.get_by_role("heading", name="Add learners")).to_have_count(0)
    expect(teacher.get_by_text("Riley")).to_have_count(0)
    fixture.layout_fits(teacher)

    # The learner is asked, agrees, and the teacher sees them.
    learner_context, learner = person("owner", 390, 844)
    learner.goto(ORIGIN + "/dashboard")
    expect(learner.get_by_role("heading", name="Share your progress with Baleni Secondary School?")).to_be_visible()
    fixture.layout_fits(learner)
    if PICTURES:
        learner.get_by_role("heading", name="Share your progress with").evaluate(
            "title => title.scrollIntoView({ block: 'center', behavior: 'instant' })")
        picture(learner, "learner-asked-phone", full=False)
    learner.get_by_role("button", name="Yes, share my progress").click()
    expect(learner.get_by_text("Sees your progress.")).to_be_visible()
    teacher.reload()
    expect(teacher.get_by_role("link", name="Riley de la Cruz Fixture")).to_be_visible()
    picture(teacher, "school-phone")
    head.goto(ORIGIN + "/school")
    picture(head, "school-learners")
    head.get_by_role("link", name="Chantel Jacobs").click()
    expect(head.get_by_role("heading", name="Chantel Jacobs")).to_be_visible()
    expect(head.get_by_text("Algebra and functions")).to_be_visible()
    fixture.layout_fits(head)
    picture(head, "school-one-learner")

    # The Excel file belongs to the school, and to nobody else.
    excel = head_context.request.get(ORIGIN + "/api/school-learners")
    assert excel.status == 200 and excel.body().startswith(b"PK")
    assert learner_context.request.get(ORIGIN + "/api/school-learners").status == 403

    # The learner stops, and is gone from the teacher's pages at once.
    learner.get_by_role("button", name="Stop sharing").click()
    expect(learner.get_by_text("Does not see your progress.")).to_be_visible()
    teacher.reload()
    expect(teacher.get_by_text("Riley")).to_have_count(0)

    # Another learner uses the school's link.
    other_context, other = person("other", 390, 844)
    other.goto(ORIGIN + "/join-school/" + link.rsplit("/", 1)[1])
    expect(other.get_by_role("heading", name="Share your progress with Baleni Secondary School?")).to_be_visible()
    fixture.layout_fits(other)
    picture(other, "join-school-phone", full=False)
    other.locator('[name="agree"]').check()
    other.get_by_role("button", name="Share my progress").click()
    expect(other.get_by_text("Sees your progress.")).to_be_visible()
    other.goto(ORIGIN + "/join-school/WRONGCODE")
    expect(other.get_by_role("heading", name="This link does not work any more")).to_be_visible()

    # A learner is not staff of the school, and a removed teacher sees nothing more.
    learner.goto(ORIGIN + "/school")
    expect(learner.get_by_role("heading", name="Open your school’s account")).to_be_visible()
    head.goto(ORIGIN + "/school/people")
    head.get_by_role("button", name="Remove Thabo Fixture").click()
    expect(head.get_by_text("can no longer sign in")).to_be_visible()
    teacher.goto(ORIGIN + "/school")
    expect(teacher.get_by_role("heading", name="Open your school’s account")).to_be_visible()
    uploads(head, head_context, person, django, mailbox)
    for context in (head_context, teacher_context, learner_context, other_context):
        context.close()
    print("SCHOOL_ACCOUNTS_PASSED", flush=True)


def main(journey=journey, server=SignInServer, **settings):
    auth = ThreadingHTTPServer(("127.0.0.1", fixture.AUTH_PORT), server)
    Thread(target=auth.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as temp:
        # Do not inherit any real AWS, database, mail, or provider credentials.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
        env.update(DJANGO_DEBUG="1", DATABASE_URL=f"sqlite:///{temp}/db.sqlite3", PYTHONPATH=temp,
                   DJANGO_SETTINGS_MODULE="school_test_settings", SUPABASE_URL=AUTH, SUPABASE_PUBLISHABLE_KEY=KEY,
                   SUPABASE_SECRET_KEY=SECRET, PUBLIC_SITE_URL=ORIGIN,
                   SITE_URL=ORIGIN, CMS_API_URL=API + "/api/v1", HOST="127.0.0.1", PORT="3011", **settings)
        Path(temp, "school_test_settings.py").write_text(
            "from amaris_cms.settings import *\n"
            "CACHES = {alias: {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', "
            "'LOCATION': alias} for alias in CACHES}\n"
            f"EMAIL_BACKEND, EMAIL_FILE_PATH = 'django.core.mail.backends.filebased.EmailBackend', {temp + '/mail'!r}\n"
            # The dashboard asks several things at once, and SQLite takes one writer at a time.
            "DATABASES['default']['OPTIONS'] = {'timeout': 20, 'transaction_mode': 'IMMEDIATE'}\n"
        )
        backend = ROOT / "backend"

        def django(code):
            subprocess.run([sys.executable, "manage.py", "shell", "-c", code], env=env, cwd=backend, check=True,
                           stdout=subprocess.DEVNULL)

        subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], env=env, cwd=backend, check=True,
                       stdout=subprocess.DEVNULL)
        processes = [
            launch([sys.executable, "manage.py", "runserver", "127.0.0.1:8912", "--noreload"], backend, env),
            launch(["node", ".output/server/index.mjs"], ROOT / "frontend", env),
        ]
        try:
            wait_http(f"{API}/health/live/")
            wait_http(ORIGIN + "/schools")
            with sync_playwright() as driver:
                browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE"), args=["--no-sandbox"])
                journey(browser, django, temp + "/mail")
                browser.close()
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                process.wait(timeout=15)
    auth.shutdown()


if __name__ == "__main__":
    add_people()
    main()
