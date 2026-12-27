"""What a school teacher in training teaches: the grades or levels, and the subjects.

The website sends a grade as "caps:Grade 10". The register keeps the words that staff read, "CAPS Grade 10".
"""

from .student_curriculum import COURSE_LEVELS, CURRICULUM_CHOICES, LEVELS

MOST_SUBJECTS = 8
LONGEST_SUBJECT = 40
# The same grades as teacherScopes in frontend/lib/student-curriculum.ts, in the order they are shown.
GRADES = {
    f"{key}:{level}": level if key == "university" else f"{name} {level.removeprefix('NCV ')}"
    for key, name in CURRICULUM_CHOICES
    if key != "adult"
    for level in COURSE_LEVELS
    if level in LEVELS[key]
}


def clean_grades(keys):
    """The chosen grades as words, or "" when there is none or one is unknown."""
    if not isinstance(keys, list) or not all(isinstance(key, str) and key in GRADES for key in keys):
        return ""
    return ", ".join(label for key, label in GRADES.items() if key in keys)


def clean_subjects(names):
    """The subjects as words, each once, or "" when there is none or one is not a subject's name."""
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return ""
    subjects: dict[str, str] = {}
    for name in (" ".join(name.split()) for name in names):
        if not 2 <= len(name) <= LONGEST_SUBJECT or "," in name or not name.isprintable():
            return ""
        subjects.setdefault(name.casefold(), name)
    return ", ".join(subjects.values()) if len(subjects) <= MOST_SUBJECTS else ""


def unknown_grades(words):
    return [label for label in _split(words) if label not in GRADES.values()]


def registered_teaching(metadata):
    """What a new teacher chose on the registration form. An answer that is not valid is asked again."""
    return {
        "teaching_grades": clean_grades(metadata.get("teaching_grades")),
        "teaching_subjects": clean_subjects(metadata.get("teaching_subjects")),
    }


def teaching(teacher):
    """What the website shows a teacher about their own classes."""
    labels = _split(teacher.teaching_grades)
    return {
        "school": teacher.institution,
        "grades": [key for key, label in GRADES.items() if label in labels],
        "subjects": _split(teacher.teaching_subjects),
    }


def save_teaching(teacher, grades, subjects):
    """Save both answers. A teacher who works in a grade they no longer chose moves to their first one."""
    teacher.teaching_grades, teacher.teaching_subjects = clean_grades(grades), clean_subjects(subjects)
    if f"{teacher.curriculum}:{teacher.academic_level}" not in grades:
        first = next(key for key in GRADES if key in grades)
        teacher.curriculum, _, teacher.academic_level = first.partition(":")
    teacher.save(update_fields=["teaching_grades", "teaching_subjects", "curriculum", "academic_level", "updated_at"])


def teacher_note(person):
    """One line for a tutor who prepares a session, or "" for a learner."""
    if not person.is_teacher:
        return ""
    teaches = " for ".join(filter(None, (person.teaching_subjects, person.teaching_grades)))
    return "This is a school teacher in training, not a learner." + (f" Teaches {teaches}." if teaches else "")


def _split(words):
    return [word.strip() for word in words.split(",") if word.strip()]
