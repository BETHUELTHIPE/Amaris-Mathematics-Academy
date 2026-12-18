"""Read-only discovery of published catalogue entries for explicit assistant filters."""

import re

from django.db.models import Q
from django.utils import timezone

from ..models import Course

GRADE = re.compile(r"\bgrades?\s*(\d{1,2})\b", re.I)
NCV_LEVEL = re.compile(r"\b(?:nc\(?v\)?\s*)?levels?\s*(\d{1,2})\b", re.I)
SEARCH = re.compile(
    r"^(?:(?:please[, ]+|(?:can|could|would) you\s+))?"
    r"(?:all\b|show\b|list\b|find\b|browse\b|what\s+(?:are|topics|courses)\b"
    r"|which\b|filter\b|search\b|courses?\b|topics?\b|(?:caps|ieb|ncv|grade)\b|nc\(v\)(?=\s))", re.I,
)
SUBJECTS = {
    "mathematical_literacy": "Mathematical Literacy",
    "mathematics": "Mathematics",
}
COURSES_PER_REPLY = 12


def discovery_filter(message):
    if not SEARCH.search(message.strip()):
        return None
    words = re.findall(r"[a-z]+", message.lower())
    kinds = set(words) & {"course", "courses", "topic", "topics"}
    if not kinds or set(words) & {"chat", "history", "refund", "invoice", "cancel", "paid", "my", "purchase", "buy"}:
        return None
    grades, levels = GRADE.findall(message), NCV_LEVEL.findall(message)
    is_range = re.search(r"\b(?:grade|level)s?\s*\d{1,2}\s*(?:[-–—]|to)\s*\d{1,2}\b", message, re.I)
    if not grades and not levels:
        return None
    programmes = set(words) & {"caps", "ieb", "ncv"}
    if re.search(r"\bnc\(v\)", message, re.I):
        programmes.add("ncv")
    both = bool(kinds & {"course", "courses"} and kinds & {"topic", "topics"})
    if both or is_range or len(grades) + len(levels) != 1 or len(programmes) > 1:
        return {"error": "Choose one filter at a time. Try ‘CAPS Grade 11 courses’ or ‘Grade 11 topics’."}
    programme = next(iter(programmes), "")
    if grades:
        number = int(grades[0])
        if not 7 <= number <= 12 or programme == "ncv":
            return {"error": "For school searches, ask for CAPS or IEB and a grade from 7 to 12."}
        level = f"Grade {number}"
    else:
        number = int(levels[0])
        if not 2 <= number <= 4 or programme not in ("", "ncv"):
            return {"error": "For NC(V), ask for Level 2, 3 or 4."}
        programme = "ncv"
        level = f"NC(V) Level {number}"
    subject = ""
    if re.search(r"\b(?:mathematical|maths?) literacy\b", message, re.I):
        subject = "mathematical_literacy"
    elif re.search(r"\b(?:mathematics|maths)\b", message, re.I):
        subject = "mathematics"
    if kinds & {"course", "courses"}:
        page = re.search(r"\bpage\s+([1-9]\d{0,2})\b", message, re.I)
        return {"kind": "courses", "programme": programme, "level": level,
                "number": number, "subject": subject, "page": int(page[1]) if page else 1}
    return {"kind": "topics", "programme": programme, "level": level, "subject": subject}


def catalogue_answer(query):
    programme, level = query["programme"], query["level"]
    # Use catalogue tags only. A reference to Grade 11 in a description is not a Grade 11 course.
    number = query["number"]
    if programme == "ncv":
        level_filter = Q(academic_level__iregex=rf"^(?:TVET\s+)?(?:NC\(?V\)?\s+)?Level\s+{number}$")
        curriculum_filter = Q(curriculum__iregex=r"(^|[^a-z0-9])NC\(?V\)?($|[^a-z0-9])")
    else:
        curriculum = programme or "caps|ieb"
        curriculum_filter = Q(curriculum__iregex=rf"(^|[^a-z0-9])({curriculum})($|[^a-z0-9])")
        level_filter = Q(academic_level__iregex=rf"^Grade\s+{number}$")
        # Include explicitly tagged multi-grade ranges, e.g. Grades 9–11.
        for start in range(1, number + 1):
            for end in range(max(start + 1, number), 13):
                level_filter |= Q(academic_level__iregex=rf"^Grades?\s+{start}\s*[-–—]\s*{end}$")
    courses = Course.objects.filter(status=Course.Status.PUBLISHED, is_published=True).filter(
        Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now()),
        curriculum_filter,
        level_filter,
    )
    if query["subject"] == "mathematical_literacy":
        courses = courses.filter(title__icontains="literacy")
    elif query["subject"] == "mathematics":
        # Course has no subject field. Only return Mathematics courses identified by their title.
        courses = courses.filter(title__iregex=r"(^|[^a-z0-9])(mathematics|maths)($|[^a-z0-9])").exclude(
            title__icontains="literacy",
        )
    page = query["page"]
    offset = (page - 1) * COURSES_PER_REPLY
    rows = list(courses.order_by("order", "title", "pk").values_list(
        "title", "curriculum", "academic_level", "slug",
    )[offset:offset + COURSES_PER_REPLY + 1])
    label = f"{programme.upper()} {level}" if programme in ("caps", "ieb") else level
    if not rows:
        return f"No published courses match {label}{' on that page' if page > 1 else ''}."
    lines = [f"Published courses for {label} (page {page}):"]
    for title, curriculum_name, academic_level, slug in rows[:COURSES_PER_REPLY]:
        clean = " ".join(f"{title} ({curriculum_name}, {academic_level})".split())
        lines.append(f"{clean} | /courses/{slug}")
    if len(rows) > COURSES_PER_REPLY:
        subject = SUBJECTS.get(query["subject"], "")
        lines.append(f"To see more, ask for ‘{label} {subject + ' ' if subject else ''}courses page {page + 1}’.")
    return "\n".join(lines)


def topic_answer(query):
    if query["programme"] == "ncv":
        return "A verified NC(V) topic guide isn’t listed yet. I won’t substitute school topics."
    if query["subject"] == "mathematical_literacy" and query["level"] in ("Grade 7", "Grade 8", "Grade 9"):
        return "Amaris lists Mathematical Literacy topics for Grades 10–12. Try asking for Mathematics at this grade."
    return f"Here are the {query['level']} topics from the Amaris booking guide."
