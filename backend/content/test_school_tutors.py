from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from .models import SiteSettings, TutorTeachingScope
from .payment_models import StudentAlert
from .school_account_models import SchoolAccount, SchoolLearner, SchoolTutor
from .school_account_tasks import assign_school_tutors
from .services import school_accounts, school_tutors
from .services.registration import update_register
from .test_school_accounts import SchoolCase

GRADE_10 = ("caps", "Grade 10")


class SchoolTutorTests(SchoolCase):
    def setUp(self):
        super().setUp()
        self.account = self.open_account()
        self.want(2)

    def want(self, learners):
        """One tutor for this many learners. Tests use small numbers instead of 40."""
        SiteSettings.objects.update_or_create(pk=1, defaults={"school_learners_per_tutor": learners})

    def tutor(self, name, *grades):
        user = get_user_model().objects.create_user(name, f"{name}@example.test", first_name=name.title())
        user.groups.add(Group.objects.get_or_create(name="Tutors")[0])
        for curriculum, level in grades:
            TutorTeachingScope.objects.create(tutor=user, curriculum=curriculum, level=level)
        update_register()
        return user

    def pupil(self, name, curriculum="caps", level="Grade 10", account=None):
        account = account or self.account
        return SchoolLearner.objects.create(
            account=account, email=f"{name}@example.test", curriculum=curriculum, academic_level=level
        )

    def names(self, account=None):
        places = SchoolTutor.objects.filter(account=account or self.account).select_related("tutor")
        return [(place.level, place.tutor.name) for place in places]

    def letters(self):
        return StudentAlert.objects.filter(key__startswith="school-tutors:").order_by("pk")

    def test_each_grade_gets_registered_tutors_of_that_grade_and_the_school_is_emailed_once(self):
        for name in ("ann", "ben", "cat"):
            self.tutor(name, GRADE_10)
        self.tutor("dan", ("ieb", "Grade 10"))
        get_user_model().objects.create_user("stranger")
        for name in ("a", "b", "c"):  # Three learners need two tutors when one tutor takes two.
            self.pupil(name)
        self.pupil("d", "ncv", "NCV Level 2")
        assign_school_tutors()
        assign_school_tutors()
        self.assertEqual(self.names(), [("Grade 10", "Ann"), ("Grade 10", "Ben")])
        letter = self.letters().get()
        self.assertEqual((letter.recipient, letter.href), ("head@example.test", "/school/tutors"))
        self.assertEqual(letter.details, ["Grade 10 CAPS: Ann, Ben", "NCV Level 2: we are still finding a tutor"])

    def test_the_work_is_shared_between_schools(self):
        self.tutor("ann", GRADE_10)
        self.tutor("ben", GRADE_10)
        other = SchoolAccount.objects.create(
            school=school_accounts.School.objects.exclude(pk=self.school.pk).first(),
            applicant_id="00000000-0000-0000-0000-000000000009",
            status="approved",
            join_code="other",
        )
        self.pupil("a")
        self.pupil("b", account=other)
        assign_school_tutors()
        self.assertEqual({name for _, name in self.names() + self.names(other)}, {"Ann", "Ben"})

    def test_a_tutor_who_leaves_is_replaced_and_the_school_is_told_a_day_later_at_most(self):
        ann = self.tutor("ann", GRADE_10)
        self.pupil("a")
        assign_school_tutors()
        ann.is_active = False
        ann.save()
        self.tutor("ben", GRADE_10)
        assign_school_tutors()
        self.assertEqual(self.names(), [("Grade 10", "Ben")])
        self.assertEqual(self.letters().count(), 1)
        SchoolAccount.objects.update(tutors_emailed_at=timezone.now() - timedelta(days=2))
        assign_school_tutors()
        self.assertEqual(self.letters().last().details, ["Grade 10 CAPS: Ben"])
        self.assertIn("A change", self.letters().last().title)

    def test_the_number_and_the_grades_can_change(self):
        for name in ("ann", "ben"):
            self.tutor(name, GRADE_10)
        for name in ("a", "b", "c"):
            self.pupil(name)
        assign_school_tutors()
        self.assertEqual(len(self.names()), 2)
        self.want(40)
        assign_school_tutors()
        self.assertEqual(self.names(), [("Grade 10", "Ann")])
        SchoolLearner.objects.all().delete()
        assign_school_tutors()
        self.assertEqual(self.names(), [])

    def test_no_tutors_means_no_email_and_a_closed_school_gets_none(self):
        self.pupil("a")
        assign_school_tutors()
        self.assertFalse(self.letters().exists())
        self.tutor("ann", GRADE_10)
        school_accounts.refuse(self.account)
        assign_school_tutors()
        self.assertEqual(self.names(), [])

    def test_a_learner_who_agreed_counts_in_their_own_grade(self):
        self.tutor("ann", ("caps", "Grade 12"))
        self.share("lerato", self.account, curriculum="caps", academic_level="Grade 12")
        assign_school_tutors()
        self.assertEqual(self.names(), [("Grade 12", "Ann")])

    def test_a_learner_whose_own_account_has_no_school_grade_counts_in_the_grade_of_the_school(self):
        self.tutor("ann", ("caps", "Grade 12"))
        student = self.share("lerato", self.account, curriculum="university", academic_level="University")
        assign_school_tutors()
        self.assertEqual(self.names(), [])  # They joined with the school's link, so nobody gave a grade.
        SchoolLearner.objects.filter(student=student).update(curriculum="caps", academic_level="Grade 12")
        assign_school_tutors()
        self.assertEqual(self.names(), [("Grade 12", "Ann")])

    def test_managers_teachers_and_staff_see_the_tutors(self):
        self.tutor("ann", GRADE_10)
        self.pupil("a")
        self.pupil("b", "ieb", "Grade 11")
        assign_school_tutors()
        data = self.ask("head", "get", "school-tutors").data
        self.assertEqual(
            [(row["grade"], len(row["tutors"])) for row in data], [("Grade 10 CAPS", 1), ("Grade 11 IEB", 0)]
        )
        self.assertTrue(data[0]["tutors"][0]["number"].startswith("TUT-"))
        school_accounts.add_teacher(
            self.account, name="Thabo", email="thabo@example.test", role="teacher", levels=["Grade 11"]
        )
        self.assertEqual([row["grade"] for row in self.ask("thabo", "get", "school-tutors").data], ["Grade 11 IEB"])
        self.assertEqual(self.ask("stranger", "get", "school-tutors").status_code, 403)
        self.client.force_login(get_user_model().objects.create_superuser("boss", "boss@example.test", "x"))
        page = self.client.get(reverse("admin:content_schoolaccount_change", args=[self.account.pk]), secure=True)
        self.assertContains(page, "Grade 10 CAPS, learners: 1. Tutors: 1 of 1")
        self.assertContains(page, "No registered tutor has this grade yet.")

    def test_grades_are_listed_from_the_lowest(self):
        for level in ("Grade 10", "Grade 8", "Grade 12", "Grade 9"):
            self.pupil(level.replace(" ", ""), level=level)
        found = [label for _, label, _ in school_tutors.tutors_by_grade(self.account)]
        self.assertEqual(found, ["Grade 8 CAPS", "Grade 9 CAPS", "Grade 10 CAPS", "Grade 12 CAPS"])

    def test_one_tutor_for_every_forty_learners(self):
        found = [school_tutors.tutors_wanted(learners, 40) for learners in (1, 40, 41, 80, 200)]
        self.assertEqual(found, [1, 1, 2, 2, 5])
