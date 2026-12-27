"""What a school, its teachers and its learners may do with a school account.

A school sees a learner's progress only while three things are true: the academy approved the school, the learner
agreed, and the person signed in works at that school. Payments, contact details and messages are never shown.
"""

from __future__ import annotations

import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from content.models import School, StudentRecord
from content.payment_models import StudentAlert
from content.school_account_models import SchoolAccount, SchoolLearner, SchoolStaff, new_join_code

Status = SchoolAccount.Status
Shares = SchoolLearner.Status
Role = SchoolStaff.Role
MAX_ROWS = 500  # Learners added in one go.
MAX_LEARNERS = 5000
MAX_STAFF = 200


class SchoolAccountError(Exception):
    """A change that is not allowed, with a sentence the person can read."""


def clean(value, length: int) -> str:
    return " ".join(str(value or "").split())[:length]


def clean_email(value) -> str | None:
    email = str(value or "").strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        return None
    return email if len(email) <= 254 else None


def _email(key: str, recipient: str, title: str, message: str, href: str, details=()) -> None:
    """Goes out within a minute with the other website emails, once for each key."""
    StudentAlert.objects.get_or_create(
        key=key,
        defaults={
            "category": "registration",
            "recipient": recipient,
            "title": title[:200],
            "message": message,
            "details": list(details),
            "href": href,
        },
    )


# The school


def staff_member(user_id: uuid.UUID, email: str) -> SchoolStaff | None:
    """The signed-in person's place at an approved school."""
    people = SchoolStaff.objects.select_related("account__school").filter(account__status=Status.APPROVED)
    person = people.filter(supabase_user_id=user_id).first()
    if person:
        return person
    person = people.filter(email=email, supabase_user_id=None).first()
    if person:
        # An address can pass to someone else one day, so from now on only this sign-in counts.
        SchoolStaff.objects.filter(pk=person.pk, supabase_user_id=None).update(supabase_user_id=user_id)
        return people.filter(pk=person.pk, supabase_user_id=user_id).first()
    return None


def apply(user_id: uuid.UUID, email: str, *, code: str, name: str, position: str, phone: str) -> SchoolAccount:
    school = School.objects.filter(code=code, is_active=True).first()
    if school is None:
        raise SchoolAccountError("Choose your school from the list.")
    if staff_member(user_id, email):
        raise SchoolAccountError("You already have a school account.")
    if SchoolAccount.objects.filter(school=school, status=Status.APPROVED).exists():
        raise SchoolAccountError(
            f"{school.name} already has an account. Ask the person who manages it to add you as a teacher."
        )
    if SchoolAccount.objects.filter(applicant_id=user_id).count() >= 5:
        raise SchoolAccountError("You asked too many times. Contact Amaris for help.")
    try:
        with transaction.atomic():
            account = SchoolAccount.objects.create(
                school=school,
                applicant_id=user_id,
                applicant_email=email,
                applicant_name=clean(name, 120),
                applicant_position=clean(position, 80),
                phone=clean(phone, 30),
            )
            admins = get_user_model().objects.filter(is_active=True, is_superuser=True).exclude(email="")
            for address in {admin.email.strip().lower() for admin in admins}:
                _email(
                    f"school-asked:{account.pk}:{address}"[:300],
                    address,
                    f"A school asks for an account: {school.name}",
                    f"{account.applicant_name} ({account.applicant_position}) asks for an account for {school.name}, "
                    f"{school.place}.",
                    f"/admin/content/schoolaccount/{account.pk}/change/",
                    ["Telephone the school to check that this person works there before you approve it."],
                )
    except IntegrityError as exc:
        raise SchoolAccountError("We already have your request. We will email you when we have checked it.") from exc
    return account


def _leave_closed_schools(who: Q, keep: SchoolAccount) -> None:
    """Someone whose old school closed its account can start again, there or at another school."""
    SchoolStaff.objects.filter(who).exclude(account__status=Status.APPROVED).exclude(account=keep).delete()


def approve(account: SchoolAccount) -> None:
    with transaction.atomic():
        account = SchoolAccount.objects.select_for_update(of=("self",)).select_related("school").get(pk=account.pk)
        if account.status == Status.APPROVED:
            return
        if SchoolAccount.objects.filter(school=account.school, status=Status.APPROVED).exists():
            raise SchoolAccountError(f"{account.school.name} already has an approved account.")
        applicant = Q(email=account.applicant_email) | Q(supabase_user_id=account.applicant_id)
        _leave_closed_schools(applicant, account)
        if SchoolStaff.objects.filter(applicant).exclude(account=account).exists():
            raise SchoolAccountError(f"{account.applicant_email} already works with another school's account.")
        account.status, account.decided_at = Status.APPROVED, timezone.now()
        account.save(update_fields=["status", "decided_at", "updated_at"])
        SchoolStaff.objects.get_or_create(
            email=account.applicant_email,
            defaults={
                "account": account,
                "name": account.applicant_name,
                "role": Role.MANAGER,
                "supabase_user_id": account.applicant_id,
            },
        )
        _email(
            f"school-approved:{account.pk}",
            account.applicant_email,
            f"{account.school.name} now has an Amaris account",
            f"Dear {account.applicant_name}, your school account is open. You can now add your learners and teachers "
            "and follow your learners' progress.",
            "/school",
        )


def refuse(account: SchoolAccount) -> None:
    """Refuse a request, or close an account that was open. The learners' own accounts are not touched."""
    with transaction.atomic():
        account = SchoolAccount.objects.select_for_update().get(pk=account.pk)
        if account.status in (Status.WAITING, Status.APPROVED):
            account.status = Status.REFUSED if account.status == Status.WAITING else Status.STOPPED
            account.decided_at = timezone.now()
            account.save(update_fields=["status", "decided_at", "updated_at"])


def change_join_code(account: SchoolAccount) -> None:
    SchoolAccount.objects.filter(pk=account.pk).update(join_code=new_join_code(), updated_at=timezone.now())


def add_learners(account: SchoolAccount, rows: list[dict]) -> dict:
    """Add learners by email. Nobody is emailed: each learner is asked on their own dashboard."""
    wanted: dict[str, SchoolLearner] = {}
    wrong = []
    for row in rows[:MAX_ROWS]:
        email = clean_email(row.get("email"))
        if email is None:
            wrong.append(clean(row.get("email") or row.get("name"), 80))
            continue
        wanted[email] = SchoolLearner(
            account=account, email=email, name=clean(row.get("name"), 160), class_name=clean(row.get("class_name"), 40)
        )
    with transaction.atomic():
        SchoolAccount.objects.select_for_update().get(pk=account.pk)
        known = {learner.email: learner for learner in account.learners.filter(email__in=wanted)}
        new = [learner for email, learner in wanted.items() if email not in known]
        if account.learners.count() + len(new) > MAX_LEARNERS:
            raise SchoolAccountError(f"A school can add up to {MAX_LEARNERS} learners. Contact Amaris to add more.")
        SchoolLearner.objects.bulk_create(new)
        for email, learner in known.items():
            # Adding someone again corrects their name or class. It never asks a learner who said no again.
            typed = wanted[email]
            learner.name, learner.class_name = typed.name or learner.name, typed.class_name or learner.class_name
            learner.save(update_fields=["name", "class_name", "updated_at"])
    return {"added": len(new), "updated": len(known), "wrong": wrong}


def add_teacher(account: SchoolAccount, *, name: str, email: str, role: str, levels: list[str]) -> SchoolStaff:
    address = clean_email(email)
    if address is None:
        raise SchoolAccountError("Enter a valid email address.")
    if account.staff.count() >= MAX_STAFF:
        raise SchoolAccountError("This school has too many people. Contact Amaris to add more.")
    try:
        with transaction.atomic():
            _leave_closed_schools(Q(email=address), account)
            person = SchoolStaff.objects.create(
                account=account,
                name=clean(name, 120),
                email=address,
                role=role,
                levels=[] if role == Role.MANAGER else levels,
            )
            _email(
                f"school-staff:{person.pk}",
                address,
                f"{account.school.name} added you on Amaris",
                f"Dear {person.name}, {account.school.name} gave you access to its learners' progress on the Amaris "
                "Mathematics Academy website. Sign in, or register, with this email address to open it.",
                "/school",
                ["If you do not work at this school, ignore this email."],
            )
    except IntegrityError as exc:
        raise SchoolAccountError("This person already has access to a school account.") from exc
    return person


def remove_staff(account: SchoolAccount, person_id: int, by: SchoolStaff) -> None:
    if person_id == by.pk:
        raise SchoolAccountError("You cannot remove yourself. Another manager can.")
    if not account.staff.filter(pk=person_id).delete()[0]:
        raise SchoolAccountError("This person is no longer on the list.")


# The learner


def links_for(student: StudentRecord):
    """Schools that added this learner, or that the learner joined."""
    return (
        SchoolLearner.objects.filter(Q(student=student) | Q(student=None, email=student.email.strip().lower()))
        .filter(account__status=Status.APPROVED)
        .select_related("account__school")
        .order_by("-created_at")
    )


def answer(student: StudentRecord, link_id: int, *, agrees: bool) -> None:
    with transaction.atomic():
        link = links_for(student).select_for_update(of=("self",)).filter(pk=link_id).first()
        if link is None:
            raise SchoolAccountError("This school no longer asks for your progress.")
        _save_answer(link, student, agrees)


def _save_answer(link: SchoolLearner, student: StudentRecord, agrees: bool) -> None:
    link.student = student
    link.status = Shares.AGREED if agrees else Shares.STOPPED
    link.agreed_at = timezone.now() if agrees else None
    link.save(update_fields=["student", "status", "agreed_at", "updated_at"])


def account_for_code(code: str) -> SchoolAccount | None:
    wanted = "".join(str(code or "").split()).replace("-", "").upper()
    accounts = SchoolAccount.objects.select_related("school").filter(status=Status.APPROVED)
    return accounts.filter(join_code=wanted).first() if wanted else None


def join(student: StudentRecord, code: str) -> SchoolAccount:
    """The learner opened their school's link and agreed."""
    account = account_for_code(code)
    if account is None:
        raise SchoolAccountError("This code does not work. Ask your school for its newest link.")
    with transaction.atomic():
        SchoolAccount.objects.select_for_update().get(pk=account.pk)
        link = links_for(student).select_for_update(of=("self",)).filter(account=account).first()
        if link is None:
            if account.learners.count() >= MAX_LEARNERS:
                raise SchoolAccountError("This school's list is full. Tell your school.")
            link = SchoolLearner(
                account=account,
                email=student.email.strip().lower(),
                added_by_school=False,
                name=f"{student.first_name} {student.last_name}".strip()[:160],
            )
            link.save()
        _save_answer(link, student, True)
    return account
