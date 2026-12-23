"""The registration scope and the AI Tutor scope must agree on every student."""

from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase

from .math_student_scope import student_scope as tutor_scope
from .models import StudentRecord
from .student_curriculum import LEVELS, pin_scope


class CurriculumScopeAlignmentTests(SimpleTestCase):
    def test_every_school_registration_has_a_matching_tutor_scope(self):
        for curriculum in ("caps", "ieb", "ncv"):
            for level in LEVELS[curriculum]:
                with self.subTest(curriculum=curriculum, level=level):
                    scope = tutor_scope(SimpleNamespace(curriculum=curriculum, academic_level=level))
                    self.assertIsNotNone(scope)
                    self.assertEqual((scope.curriculum, scope.level), (curriculum, int(level.split()[-1])))

    def test_registrations_without_school_material_have_no_tutor_scope(self):
        for curriculum in ("university", "adult"):
            for level in LEVELS[curriculum]:
                with self.subTest(curriculum=curriculum):
                    self.assertIsNone(tutor_scope(SimpleNamespace(curriculum=curriculum, academic_level=level)))


class SavedScopeTests(TestCase):
    def test_saved_registration_sets_the_tutor_scope_once(self):
        student = StudentRecord.objects.create(supabase_user_id="3f3b6a53-6c14-4b7b-9e0f-2d1f5b0f7a10")
        self.assertIsNone(tutor_scope(student))
        pin_scope(student, "ncv", "NCV Level 3")
        pin_scope(student, "caps", "Grade 12")
        scope = tutor_scope(StudentRecord.objects.get(pk=student.pk))
        self.assertEqual((scope.curriculum, scope.grade_key), ("ncv", "ncv-level-3"))
