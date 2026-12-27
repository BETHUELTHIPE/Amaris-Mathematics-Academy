from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from .models import TutorTeachingScope


class TutorScopeAdminTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.client.force_login(users.create_superuser("boss", "boss@example.test", "x"))
        self.tutor = users.create_user("ann", "ann@example.test")
        self.tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
        self.add = reverse("admin:content_tutorteachingscope_add")

    def save(self, *grades, tutor=None):
        return self.client.post(self.add, {"tutor": (tutor or self.tutor).pk, "grades": grades}, secure=True)

    def found(self, **query):
        return set(TutorTeachingScope.objects.filter(**query).values_list("curriculum", "level"))

    def test_the_form_offers_only_grades_the_academy_serves(self):
        page = self.client.get(self.add, secure=True)
        for grade in ("CAPS Grade 8", "IEB Grade 12", "NCV Level 4", "University", "Adult learner"):
            self.assertContains(page, grade)
        self.assertNotContains(page, "Grade 7")
        self.assertNotContains(page, 'name="level"')

    def test_the_form_lists_only_active_tutors_and_says_how_to_add_one(self):
        users = get_user_model().objects
        users.create_user("learner", "learner@example.test")
        left = users.create_user("left", "left@example.test", is_active=False)
        left.groups.add(*self.tutor.groups.all())
        page = self.client.get(self.add, secure=True)
        self.assertEqual(list(page.context["adminform"].form.fields["tutor"].queryset), [self.tutor])
        self.assertContains(page, "ann@example.test")
        self.assertNotContains(page, "learner@example.test")
        self.assertContains(page, reverse("admin:auth_user_changelist"))
        self.assertContains(page, "put them in the Tutors group")

    def test_several_grades_are_saved_at_once_and_a_stopped_one_starts_again(self):
        TutorTeachingScope.objects.create(tutor=self.tutor, curriculum="caps", level="Grade 10", active=False)
        self.assertEqual(self.save("caps:Grade 10", "ieb:Grade 11", "ncv:NCV Level 2").status_code, 302)
        wanted = {("caps", "Grade 10"), ("ieb", "Grade 11"), ("ncv", "NCV Level 2")}
        self.assertEqual(self.found(active=True), wanted)
        self.assertEqual(self.save("university:University").status_code, 302)
        self.assertEqual(self.found(), {*wanted, ("university", "University")})

    def test_wrong_choices_save_nothing(self):
        learner = get_user_model().objects.create_user("learner")
        self.assertContains(self.save("caps:Grade 10", tutor=learner), "Select a valid choice.")
        self.assertEqual(self.save().status_code, 200)
        self.assertEqual(self.save("caps:NCV Level 2").status_code, 200)
        self.assertEqual(self.found(), set())

    def test_an_entry_can_be_stopped(self):
        scope = TutorTeachingScope.objects.create(tutor=self.tutor, curriculum="caps", level="Grade 10")
        page = reverse("admin:content_tutorteachingscope_change", args=[scope.pk])
        self.assertContains(self.client.get(page, secure=True), "Grade 10")
        self.assertEqual(self.client.post(page, {}, secure=True).status_code, 302)
        self.assertEqual(self.found(active=False), {("caps", "Grade 10")})
