"""Student and tutor numbers, the emails that carry them, and the register of tutors.

A student is registered when they first open the website with a verified email address. A tutor is
registered when the academy approves them, which means an active account in the Tutors group.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from content.models import StudentRecord, TutorRecord
from content.payment_models import StudentAlert

TUTOR_GROUP = "Tutors"


def number_email_key(person: StudentRecord | TutorRecord) -> str:
    return f"{'student' if isinstance(person, StudentRecord) else 'tutor'}-number:{person.pk}"


def _number_email(person: StudentRecord | TutorRecord) -> dict:
    if isinstance(person, StudentRecord):
        kind, number, href = "teacher" if person.is_teacher else "student", person.student_number, "/dashboard"
        welcome = f"Welcome to Amaris Mathematics Academy. You are now registered as a {kind}."
        if person.is_teacher:
            welcome += " On your dashboard you can request a video, book a live session and open the AI Tutor."
    else:
        kind, number, href = "tutor", person.tutor_number, "/tutor/dashboard"
        welcome = "Welcome to Amaris Mathematics Academy. You are now registered as one of our tutors."
    return {
        "recipient": person.email,
        "category": "registration",
        "title": f"Your {kind} number",
        "message": welcome,
        "details": [
            f"Your {kind} number: {number}",
            "This number belongs only to you. Please give it when you contact us. "
            "It is not a password, and you still sign in with your email address.",
        ],
        "href": href,
    }


def email_number(person: StudentRecord | TutorRecord, *, again: bool = False) -> bool:
    """Queue the email with this person's number. It goes out once, unless staff ask for it again."""
    if not person.email:
        return False
    alert, created = StudentAlert.objects.get_or_create(key=number_email_key(person), defaults=_number_email(person))
    if again and not created:
        for field, value in {**_number_email(person), "sent_at": None, "attempts": 0, "last_error": ""}.items():
            setattr(alert, field, value)
        alert.save()
    return created or again


def register_student(student: StudentRecord) -> None:
    student.assign_number()
    email_number(student)


def approved_tutors():
    return get_user_model().objects.filter(is_active=True, groups__name=TUTOR_GROUP)


def _name(tutor) -> str:
    return tutor.get_full_name().strip() or tutor.get_username()


def update_register() -> None:
    """Bring the registers up to date. Runs every half minute, so it only touches what changed."""
    # Students saved by an older copy of the website while a new one was being released.
    for student in StudentRecord.objects.filter(student_number=None)[:100]:
        with transaction.atomic():
            register_student(student)

    for tutor in approved_tutors().filter(tutor_record=None):
        with transaction.atomic():
            record, created = TutorRecord.objects.get_or_create(
                tutor=tutor, defaults={"name": _name(tutor), "email": tutor.email}
            )
            if created:
                email_number(record)

    working = Q(tutor__in=approved_tutors())
    now = timezone.now()
    TutorRecord.objects.filter(~working | Q(tutor=None), left_at=None).update(left_at=now, updated_at=now)
    TutorRecord.objects.filter(working).exclude(left_at=None).update(left_at=None, updated_at=now)

    for record in TutorRecord.objects.exclude(tutor=None).select_related("tutor").iterator():
        assert record.tutor is not None
        name, email = _name(record.tutor), record.tutor.email
        if (record.name, record.email) == (name, email):
            continue
        first_address = not record.email
        record.name, record.email = name, email
        with transaction.atomic():
            record.save(update_fields=["name", "email", "updated_at"])
            if first_address:
                email_number(record)
