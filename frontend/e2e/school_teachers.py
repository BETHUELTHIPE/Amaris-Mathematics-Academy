"""A school teacher registers for training, changes grade, books a session and opens the AI Tutor. Everyone is made up."""

import json
import re

import school_accounts as school
import student_dashboard_speed as fixture
from playwright.sync_api import expect
from student_curriculum_scope import ORIGIN

PASSWORD = "Made-up-password-1"
TUTOR = r"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
tutor = get_user_model().objects.create_user("tutor", "tutor@example.test", first_name="Naledi", last_name="Tutor")
tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
"""
PAID = r"""
from django.utils import timezone
from content.models import LiveClassBooking, StudentRecord
teacher = StudentRecord.objects.get(email="thandi@example.test")
assert teacher.is_teacher and teacher.is_adult and teacher.student_number.startswith("TCH-")
assert teacher.teaching_grades == "IEB Grade 12, NC(V) Level 3, University"
assert teacher.teaching_subjects == "Mathematics, Mathematical Literacy, Physical Sciences, Accounting"
assert LiveClassBooking.objects.get().student == teacher
LiveClassBooking.objects.update(status="confirmed", paid_at=timezone.now(), gateway_verified_at=timezone.now())
"""


class RegistrationServer(school.SignInServer):
    """Supabase's calls to register, and to verify the email address with a code."""

    def do_POST(self):
        path = self.path.split("?")[0]
        if path not in ("/auth/v1/signup", "/auth/v1/verify"):
            return super().do_POST()
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        who = body["email"].split("@")[0]
        if path == "/auth/v1/signup":
            school.add_person(who, 5, body["data"])
            return self.respond({**fixture.SESSIONS[who]["user"], "email_confirmed_at": None})
        assert body["token"] == "123456"
        return self.respond(fixture.SESSIONS[who])


def teaches(page, grades, subjects):
    for name, values in (("teachingGrade", grades), ("teachingSubject", subjects)):
        for value in values:
            page.locator(f'[name="{name}"][value="{value}"]').check()


def register(page):
    page.goto(ORIGIN + "/teachers")
    fixture.layout_fits(page)
    school.picture(page, "training-phone")
    page.get_by_role("link", name="Register as a teacher").click()
    expect(page.get_by_role("heading", name="Create your teacher account")).to_be_visible()
    fixture.layout_fits(page)
    school.picture(page, "register-phone")
    for name, value in {"firstName": "Thandi", "lastName": "Made-up", "email": "thandi@example.test",
                        "mobile": "071 000 0000", "institution": "Made-up High School", "password": PASSWORD,
                        "confirmPassword": PASSWORD}.items():
        page.locator(f'[name="{name}"]').fill(value)
    page.locator('[name="province"]').select_option("Gauteng")
    page.locator('[name="city"]').select_option("Pretoria")
    expect(page.locator('[name="curriculum"], [name="adult"], [name="parentName"], [value^="adult"]')).to_have_count(0)
    page.locator('[name="terms"]').check()
    page.get_by_role("button", name="Create teacher account").click()
    message = page.locator('[name="teachingGrade"]').first.evaluate("box => box.validationMessage")
    assert message == "Choose at least one grade or level that you teach.", message
    teaches(page, ("caps:Grade 10", "ieb:Grade 12", "ncv:NCV Level 3"), ("Mathematics", "Physical Sciences"))
    page.locator('[name="otherSubjects"]').fill("Accounting")
    school.picture(page, "register-filled-phone")
    page.get_by_role("button", name="Create teacher account").click()
    page.wait_for_url("**/verify-email**")
    page.locator('[name="token"]').fill("123456")
    page.get_by_role("button", name="Verify", exact=False).first.click()
    page.wait_for_url("**/dashboard**")


def journey(browser, django, mailbox):
    def person(who, width=1280, height=900, signed=True):
        context = fixture.signed_context(browser, ORIGIN, width, height, who=who, signed=signed)
        context.set_default_timeout(12_000)
        return context, context.new_page()

    django(TUTOR)
    context, page = person("nobody", signed=False)
    page.goto(ORIGIN + "/teachers")
    page.wait_for_timeout(2500)  # The graph draws itself.
    school.picture(page, "training-computer")
    page.locator("summary", has_text="Academy").first.click()
    expect(page.get_by_role("link", name="Training for teachers").first).to_be_visible()
    page.wait_for_timeout(600)
    school.picture(page, "menu-computer", full=False)
    context.close()

    context, page = person("nobody", 390, 844, signed=False)
    register(page)
    expect(page.get_by_text("Teacher workspace", exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile(r"^TCH-\d{4}-\d{5}$"))).to_be_visible()
    expect(page.get_by_text("Mathematics, Physical Sciences, Accounting at Made-up High School")).to_be_visible()
    expect(page.get_by_text("You are preparing for CAPS · Grade 10.")).to_be_visible()
    for name in ("Book a live session", "Request a training video", "Open the AI Tutor"):
        expect(page.get_by_role("link", name=name)).to_be_visible()
    fixture.layout_fits(page)
    school.picture(page, "dashboard-phone")

    # One tap moves to another class, on the page they are on.
    for path, shown in (("/dashboard", "NC(V) · NCV Level 3"), ("/dashboard/exam-papers", "CAPS · Grade 10")):
        page.goto(ORIGIN + path)
        page.get_by_role("button", name=shown).click()
        expect(page.get_by_text(f"You are preparing for {shown}.")).to_be_visible()
        assert page.url == ORIGIN + path, page.url

    # They change what they teach, and leave the class they were in.
    page.get_by_role("link", name="Change what you teach").click()
    expect(page.locator('[name="teachingGrade"]:checked')).to_have_count(3)
    expect(page.locator('[name="otherSubjects"]')).to_have_value("Accounting")
    page.locator('[value="caps:Grade 10"]').uncheck()
    teaches(page, ("university:University",), ("Mathematical Literacy",))
    page.get_by_role("button", name="Save grades and subjects").click()
    expect(page.get_by_text("Your grades and subjects are saved.")).to_be_visible()
    fixture.layout_fits(page)
    school.picture(page, "what-you-teach-phone")
    page.goto(ORIGIN + "/dashboard")
    expect(page.get_by_text("You are preparing for IEB · Grade 12.")).to_be_visible()
    expect(page.get_by_role("button", name="University")).to_be_visible()
    expect(page.get_by_role("button", name="CAPS · Grade 10")).to_have_count(0)
    fixture.layout_fits(page)

    # Nobody gets reports about a teacher.
    page.goto(ORIGIN + "/dashboard/account")
    expect(page.get_by_text("Teacher number")).to_be_visible()
    expect(page.get_by_text(re.compile("parent|guardian", re.I))).to_have_count(0)
    page.goto(ORIGIN + "/dashboard/ai-math-tutor")
    expect(page.get_by_role("heading", name="Opens after your first payment")).to_be_visible()

    # The same video request and live session as a student.
    page.goto(ORIGIN + "/request-a-video")
    expect(page.get_by_role("heading", name="Send the exact mathematics work you want explained.")).to_be_visible()
    expect(page.locator('form [name="programme"]')).to_be_visible()
    page.goto(ORIGIN + "/book-online-live-class?programme=university&subject=mathematics&level=Year+1&topic=Teaching+limits")
    page.locator('[name="tutor"]').select_option(label="Naledi Tutor")
    page.locator('[name="date"]').fill(page.locator('[name="date"]').get_attribute("max"))
    page.locator('[name="time"]').select_option("16:00")
    fixture.layout_fits(page)
    page.locator('form:has([name="time"]) button[type="submit"]').last.click()
    page.wait_for_url("**/book-online-live-class/confirmation**")
    django(PAID)
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(ORIGIN + "/dashboard/ai-math-tutor")
    expect(page.get_by_text("You are preparing for IEB · Grade 12.")).to_be_visible()
    expect(page.get_by_role("heading", name="Opens after your first payment")).to_have_count(0)
    expect(page.get_by_role("heading", name="Tutor unavailable")).to_have_count(0)
    school.picture(page, "ai-tutor-computer")
    page.goto(ORIGIN + "/dashboard")
    school.picture(page, "dashboard-computer")
    page.goto(ORIGIN + "/dashboard/learning-profile")
    school.picture(page, "what-you-teach-computer")
    context.close()

    # Someone who already has a sign-in, such as a teacher on a school account, gives only what is missing.
    school.add_person("sipho", 6, {"first_name": "Sipho", "last_name": "Made-up"})
    context, page = person("sipho", 390, 844)
    page.goto(ORIGIN + "/teachers/register")
    page.wait_for_url("**/account/complete-profile?as=teacher**")
    expect(page.get_by_text("Teacher registration", exact=True)).to_be_visible()
    expect(page.locator('[name="adult"]')).to_have_count(0)
    page.locator('[name="mobile"]').fill("071 000 0000")
    page.locator('[name="province"]').select_option("Gauteng")
    page.locator('[name="city"]').select_option("Pretoria")
    teaches(page, ("ncv:NCV Level 2",), ("Mathematics",))
    page.locator('[name="institution"]').fill("Made-up College")
    page.locator('[name="terms"]').check()
    page.get_by_role("button", name="Save and continue").click()
    page.wait_for_url("**/dashboard")
    expect(page.get_by_text("Teacher workspace", exact=True)).to_be_visible()
    context.close()

    # A learner's pages stay as they were.
    context, page = person("owner")
    page.goto(ORIGIN + "/dashboard")
    expect(page.get_by_text("Student workspace", exact=True)).to_be_visible()
    expect(page.get_by_text("Your learning profile:")).to_be_visible()
    expect(page.get_by_role("link", name="Change what you teach")).to_have_count(0)
    page.goto(ORIGIN + "/dashboard/learning-profile")
    expect(page.get_by_role("button", name="Save grades and subjects")).to_have_count(0)
    context.close()
    print("SCHOOL_TEACHERS_PASSED", flush=True)


if __name__ == "__main__":
    school.main(journey, RegistrationServer, AMARIS_MATH_TUTOR_ENABLED="true", AMARIS_MATH_TUTOR_API_KEY="made-up",
                AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY="made-up", AMARIS_MATH_TUTOR_S3_BUCKET="made-up")
