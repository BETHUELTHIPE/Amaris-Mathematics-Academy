"""Server-owned scope for private student teaching material."""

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
# What a new course may use, so that students who registered with it can enrol.
COURSE_CURRICULA = ("CAPS", "IEB", "CAPS / IEB", "NC(V)", "University", "Adult learner")
COURSE_LEVELS = (
    *(f"Grade {grade}" for grade in range(7, 13)),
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
            .update(curriculum=curriculum, academic_level=level, updated_at=now)
        )
        if updated:
            student.curriculum, student.academic_level, student.updated_at = curriculum, level, now
        else:
            student.refresh_from_db(fields=("curriculum", "academic_level", "updated_at"))
    return student_scope(student)


def matching_courses(queryset, student, *, prefix=""):
    curriculum, level = student_scope(student)
    if not curriculum:
        return queryset.none()
    allowed = Q()
    for label in _COURSE_LABELS[curriculum]:
        allowed |= Q(**{f"{prefix}curriculum__iexact": label})
    return queryset.filter(allowed, **{f"{prefix}academic_level__iexact": level})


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
