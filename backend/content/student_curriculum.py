"""Server-owned scope for private student teaching material."""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

CURRICULUM_CHOICES = (
    ("caps", "CAPS"),
    ("ieb", "IEB"),
    ("ncv", "NC(V)"),
    ("university", "University"),
    ("adult", "Adult learner"),
)
_GRADE_LEVELS = frozenset(f"Grade {grade}" for grade in range(7, 13))
LEVELS = {
    "caps": _GRADE_LEVELS,
    "ieb": _GRADE_LEVELS,
    "ncv": frozenset(f"NCV Level {level}" for level in range(2, 5)),
    "university": frozenset(("University",)),
    "adult": frozenset(("Adult learner",)),
}
# Whom the academy serves (Bethuel, 26 December 2026): Grades 8 to 12 and NC(V) Levels 2 to 4. Grade 7 stays
# valid above, so that students who registered with it keep what they have. New courses cannot use it.
# What a new course may use, so that students who registered with it can enrol.
COURSE_CURRICULA = ("CAPS", "IEB", "CAPS / IEB", "NC(V)", "University", "Adult learner")
COURSE_LEVELS = (
    *(f"Grade {grade}" for grade in range(8, 13)),
    *(f"NCV Level {level}" for level in range(2, 5)),
    "University",
    "Adult learner",
)
_COURSE_LABELS = {
    "caps": ("CAPS", "CAPS / IEB"),
    "ieb": ("IEB", "CAPS / IEB"),
    "ncv": ("NCV", "NC(V)"),
    "university": ("University", "Higher Education"),
    "adult": ("Adult", "Adult learner"),
}


def valid_scope(curriculum, level):
    if not isinstance(curriculum, str) or not isinstance(level, str):
        return False
    return level in LEVELS.get(curriculum, ())


def student_scope(student):
    pair = (student.curriculum, student.academic_level)
    return pair if valid_scope(*pair) else ("", "")


def pin_scope(student, curriculum, level):
    """First verified choice wins, even on concurrent requests."""
    if valid_scope(curriculum, level) and not student.curriculum:
        now = timezone.now()
        updated = (
            type(student)
            .objects.filter(pk=student.pk, curriculum="")
            .update(curriculum=curriculum, academic_level=level, grade_year=school_year(now), updated_at=now)
        )
        if updated:
            student.curriculum, student.academic_level, student.updated_at = curriculum, level, now
            student.grade_year = school_year(now)
        else:
            student.refresh_from_db(fields=("curriculum", "academic_level", "grade_year", "updated_at"))
    return student_scope(student)


def school_year(moment=None):
    """South African schools and TVET colleges move learners up on 1 January."""
    return timezone.localtime(moment).year


def next_level(curriculum, level):
    """The grade or NC(V) level after this one, or None at the end and outside school and TVET."""
    if curriculum not in ("caps", "ieb", "ncv") or not valid_scope(curriculum, level):
        return None
    name, _, number = level.rpartition(" ")
    following = f"{name} {int(number) + 1}"
    return following if following in LEVELS[curriculum] else None


def new_year_choices(student):
    """What the student may answer when a new school year has started: the same grade, or the next one."""
    curriculum, level = student_scope(student)
    following = None if student.is_teacher else next_level(curriculum, level)
    if not following or not student.grade_year or student.grade_year >= school_year():
        return []
    return [following, level]


def answer_new_year(student, level):
    """Save the grade for this school year, once. Returns False when there is nothing to answer.

    The old grade is kept, so that courses paid for in it stay open.
    """
    if level not in new_year_choices(student):
        return False
    curriculum, before = student_scope(student)
    now = timezone.now()
    with transaction.atomic():
        updated = (
            type(student)
            .objects.filter(pk=student.pk, curriculum=curriculum, academic_level=before, grade_year=student.grade_year)
            .update(academic_level=level, grade_year=school_year(now), updated_at=now)
        )
        if updated and level != before:
            student.past_grades.create(curriculum=curriculum, academic_level=before, school_year=student.grade_year)
    student.refresh_from_db(fields=("curriculum", "academic_level", "grade_year", "updated_at"))
    return bool(updated)


def change_teacher_scope(teacher, curriculum, level):
    """A teacher has several classes, so they choose the grade or level to work in as often as they like."""
    if not teacher.is_teacher or not valid_scope(curriculum, level):
        return False
    teacher.curriculum, teacher.academic_level = curriculum, level
    teacher.save(update_fields=["curriculum", "academic_level", "updated_at"])
    return True


def matching_courses(queryset, student, *, prefix="", past_grades=False):
    """Courses for the student's grade, and with past_grades also for the grades they were in before.

    A teacher may take a course of any grade, and keeps it when they work in another one.
    """
    if student.is_teacher:
        return queryset
    curriculum, level = student_scope(student)
    if not curriculum:
        return queryset.none()
    scopes = {(curriculum, level)}
    if past_grades:
        scopes.update(student.past_grades.values_list("curriculum", "academic_level"))
    allowed = Q()
    for curriculum, level in scopes:
        for label in _COURSE_LABELS[curriculum]:
            allowed |= Q(**{f"{prefix}curriculum__iexact": label, f"{prefix}academic_level__iexact": level})
    return queryset.filter(allowed)


def course_enrolment_open(curriculum, level):
    """Whether any registered student could buy a course with these labels."""
    return any(
        curriculum.casefold() in {label.casefold() for label in labels}
        and level.casefold() in {allowed.casefold() for allowed in LEVELS[key]}
        for key, labels in _COURSE_LABELS.items()
    )


def matching_documents(queryset, student):
    curriculum, level = student_scope(student)
    if not curriculum:
        return queryset.none()
    return queryset.filter(curriculum=curriculum, level=level)
