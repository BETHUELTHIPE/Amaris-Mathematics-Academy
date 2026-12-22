"""One authoritative academic scope for the paid AI Tutor."""

from dataclasses import dataclass

from rest_framework.exceptions import PermissionDenied


@dataclass(frozen=True)
class MathStudentScope:
    curriculum: str
    level: int

    @property
    def grade_key(self):
        prefix = "ncv-level-" if self.curriculum == "ncv" else "grade-"
        return f"{prefix}{self.level}"

    def allows_activity(self, track, level):
        return track.partition("-")[0] == self.curriculum and level == str(self.level)

    def allows_topic(self, request):
        return request.get("curriculum") == self.curriculum and request.get("grade") == self.level


def student_scope(student):
    curriculum = getattr(student, "curriculum", "")
    academic_level = student.academic_level
    if curriculum in ("caps", "ieb"):
        levels = {f"Grade {n}": n for n in range(7, 13)}
    elif curriculum == "ncv":
        levels = {f"NCV Level {n}": n for n in range(2, 5)}
    else:
        return None
    if academic_level not in levels:
        return None
    return MathStudentScope(curriculum, levels[academic_level])


def require_scope(student):
    scope = student_scope(student)
    if scope is None:
        raise PermissionDenied("Confirm your school curriculum and grade or NC(V) level before using AI Tutor.")
    return scope


def require_matching_scope(student, curriculum, grade_key):
    scope = require_scope(student)
    if (curriculum, grade_key) != (scope.curriculum, scope.grade_key):
        raise PermissionDenied("This material is not available for your registered curriculum and level.")
    return scope
