"""A school opens an account, a learner agrees to share, and a teacher follows them. Everyone is made up.

It uses the built website, Django with a temporary database and the local sign-in of student_dashboard_speed.py.
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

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


def add_people():
    """Two people without any student details: the head of a school and a teacher."""
    for who, first, number in (("head", "Nomsa", 1), ("teacher", "Thabo", 2)):
        session = copy.deepcopy(fixture.SESSIONS["other"])
        head, _, _ = session["access_token"].split(".")
        user = session["user"]
        user.update(id=f"00000000-0000-4000-8000-00000000020{number}", email=f"{who}@example.test",
                    user_metadata={"first_name": first, "last_name": "Fixture"})
        claims = {"sub": user["id"], "iat": session["expires_at"] - 3600, "exp": session["expires_at"], "email": user["email"],
                  "aud": "authenticated", "iss": AUTH + "/auth/v1", "role": "authenticated"}
        body = f"{head}.{fixture.b64(json.dumps(claims).encode())}"
        signed = fixture.hmac.new(b"dashboard-local-fixture-only", body.encode(), fixture.hashlib.sha256).digest()
        session["access_token"] = f"{body}.{fixture.b64(signed)}"
        fixture.SESSIONS[who] = session


def picture(page, name, full=True):
    if PICTURES:
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(Path(PICTURES, f"{name}.png")), full_page=full)


def journey(browser, django):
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
    for context in (head_context, teacher_context, learner_context, other_context):
        context.close()
    print("SCHOOL_ACCOUNTS_PASSED", flush=True)


def main():
    add_people()
    auth = ThreadingHTTPServer(("127.0.0.1", fixture.AUTH_PORT), fixture.FixtureServer)
    Thread(target=auth.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as temp:
        # Do not inherit any real AWS, database, mail, or provider credentials.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
        env.update(DJANGO_DEBUG="1", DATABASE_URL=f"sqlite:///{temp}/db.sqlite3", PYTHONPATH=temp,
                   DJANGO_SETTINGS_MODULE="school_test_settings", SUPABASE_URL=AUTH, SUPABASE_PUBLISHABLE_KEY=KEY,
                   SITE_URL=ORIGIN, CMS_API_URL=API + "/api/v1", HOST="127.0.0.1", PORT="3011")
        Path(temp, "school_test_settings.py").write_text(
            "from amaris_cms.settings import *\n"
            "CACHES = {alias: {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', "
            "'LOCATION': alias} for alias in CACHES}\n"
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
                journey(browser, django)
                browser.close()
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                process.wait(timeout=15)
    auth.shutdown()


if __name__ == "__main__":
    main()
