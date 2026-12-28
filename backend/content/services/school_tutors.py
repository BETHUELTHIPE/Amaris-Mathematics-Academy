"""Give every grade of every school one registered tutor for every 40 learners, and email the school who they are.

A tutor can be chosen for a grade when the academy gave them that grade under Tutor teaching scopes in the admin.
Tutors with the fewest places are chosen first, so the work is shared. One tutor may serve several schools.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from content.models import SiteSettings, TutorRecord, TutorTeachingScope
from content.school_account_models import SchoolAccount, SchoolLearner, SchoolStaff, SchoolTutor
from content.student_curriculum import CURRICULUM_CHOICES, LEVELS

from .registration import approved_tutors
from .school_accounts import _email

Grade = tuple[str, str]  # Curriculum and level.
CURRICULA = dict(CURRICULUM_CHOICES)
SCHOOL_GRADES = [
    (curriculum, level)
    for curriculum in ("caps", "ieb", "ncv")
    for level in sorted(LEVELS[curriculum], key=lambda name: int(name.split()[-1]))
]
EMAIL_AGAIN = timedelta(days=1)


def learners_per_tutor() -> int:
    """Staff change it under Site settings."""
    return max(1, (SiteSettings.objects.first() or SiteSettings()).school_learners_per_tutor)


def tutors_wanted(learners: int, for_one: int) -> int:
    return -(-learners // for_one)


def grade_label(grade: Grade) -> str:
    curriculum, level = grade
    return level if curriculum == "ncv" else f"{level} {CURRICULA[curriculum]}"


def grades_of(accounts) -> dict[int, Counter[Grade]]:
    """Learners in each grade of each school: in their own grade once they agreed, and until then in the school's.

    The school's grade also counts when their own is not a school grade, such as University.
    """
    found: dict[int, Counter[Grade]] = defaultdict(Counter)
    agreed = Q(status=SchoolLearner.Status.AGREED)
    rows = (
        SchoolLearner.objects.filter(~agreed | Q(student__is_active=True), account__in=accounts)
        .order_by()
        .values_list(
            "account", "status", "student__curriculum", "student__academic_level", "curriculum", "academic_level"
        )
        .annotate(Count("pk"))
    )
    for account, status, own_curriculum, own_level, curriculum, level, number in rows:
        own = (own_curriculum, own_level)
        grade = own if status == SchoolLearner.Status.AGREED and own in SCHOOL_GRADES else (curriculum, level)
        if grade in SCHOOL_GRADES:
            found[account][grade] += number
    return found


def tutors_by_grade(account: SchoolAccount) -> list[tuple[Grade, str, list[TutorRecord]]]:
    chosen: dict[Grade, list[TutorRecord]] = {grade: [] for grade in grades_of([account.pk]).get(account.pk, ())}
    for place in account.tutors.select_related("tutor"):
        chosen.setdefault((place.curriculum, place.level), []).append(place.tutor)
    return [(grade, grade_label(grade), chosen[grade]) for grade in SCHOOL_GRADES if grade in chosen]


def _tutors_for_grades() -> dict[Grade, list[int]]:
    tutors: dict[Grade, list[int]] = defaultdict(list)
    scopes = TutorTeachingScope.objects.filter(
        active=True, tutor__in=approved_tutors(), tutor__tutor_record__left_at=None
    )
    for record, curriculum, level in scopes.order_by("tutor__tutor_record").values_list(
        "tutor__tutor_record", "curriculum", "level"
    ):
        if record:
            tutors[curriculum, level].append(record)
    return tutors


def assign_tutors() -> None:
    """Fill empty places, and take away tutors who left or no longer teach the grade. Runs every few minutes."""
    accounts = SchoolAccount.objects.filter(status=SchoolAccount.Status.APPROVED)
    for_one, able, learners = learners_per_tutor(), _tutors_for_grades(), grades_of(accounts)
    places = Counter(SchoolTutor.objects.filter(account__in=accounts).order_by().values_list("tutor", flat=True))
    for pk in list(accounts.order_by("decided_at", "pk").values_list("pk", flat=True)):
        with transaction.atomic():
            account = accounts.select_for_update(of=("self",)).select_related("school").filter(pk=pk).first()
            if account is None:
                continue
            wanted = {grade: tutors_wanted(number, for_one) for grade, number in learners[pk].items()}
            if _fill(account, wanted, able, places):
                account.tutors_changed_at = timezone.now()
                account.save(update_fields=["tutors_changed_at"])
            _tell(account)


def _fill(account: SchoolAccount, wanted: dict[Grade, int], able, places: Counter) -> bool:
    keep: dict[Grade, set[int]] = defaultdict(set)
    gone = []
    for place in account.tutors.order_by("pk"):
        grade = (place.curriculum, place.level)
        if place.tutor_id in able.get(grade, ()) and len(keep[grade]) < wanted.get(grade, 0):
            keep[grade].add(place.tutor_id)
        else:
            gone.append(place.pk)
            places[place.tutor_id] -= 1
    new = []
    for grade in SCHOOL_GRADES:
        if grade in wanted:
            free = sorted(set(able.get(grade, ())) - keep[grade], key=lambda tutor: (places[tutor], tutor))
            for tutor in free[: wanted[grade] - len(keep[grade])]:
                new.append(SchoolTutor(account=account, tutor_id=tutor, curriculum=grade[0], level=grade[1]))
                places[tutor] += 1
    SchoolTutor.objects.filter(pk__in=gone).delete()
    SchoolTutor.objects.bulk_create(new)
    return bool(gone or new)


def _tell(account: SchoolAccount) -> None:
    """One email with the whole list, to the people who manage the school's account, and at most one a day."""
    now = timezone.now()
    if not account.tutors_changed_at or (account.tutors_emailed_at and account.tutors_emailed_at > now - EMAIL_AGAIN):
        return
    grades = tutors_by_grade(account)
    if not any(tutors for *_, tutors in grades):
        return
    first = account.tutors_emailed_at is None
    details = [
        f"{label}: " + (", ".join(tutor.name for tutor in tutors) or "we are still finding a tutor")
        for _, label, tutors in grades
    ]
    for manager in account.staff.filter(role=SchoolStaff.Role.MANAGER):
        _email(
            f"school-tutors:{account.pk}:{manager.pk}:{now.timestamp()}",
            manager.email,
            f"{'Your' if first else 'A change to your'} Amaris tutors at {account.school.name}"[:200],
            f"Dear {manager.name}, these are the Amaris tutors for each grade of {account.school.name}"
            f"{'' if first else ' from today'}.",
            "/school/tutors",
            details,
        )
    account.tutors_changed_at, account.tutors_emailed_at = None, now
    account.save(update_fields=["tutors_changed_at", "tutors_emailed_at"])
