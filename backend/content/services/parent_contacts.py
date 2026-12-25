"""Who receives a student's progress reports.

A learner under 18 must name a parent or guardian, and an adult may. The parent is sent one link. Nothing
about the student is sent until the parent opens that link and agrees, and the same link stops the reports.
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from content.models import StudentRecord
from content.parent_report_models import ParentContact, new_token
from content.payment_models import StudentAlert

Status = ParentContact.Status
ASK_AGAIN_AFTER = timedelta(days=7)
MAX_ASKS = 2  # The first email and one reminder.
MAX_ADDRESSES = 5  # So that nobody can use the form to send mail to strangers.


class ParentContactError(Exception):
    """A change that is not allowed, with a sentence the student can read."""


def reports_enabled() -> bool:
    return bool(getattr(settings, "AMARIS_PARENT_REPORTS_ENABLED", False))


def _clean(value, length: int) -> str:
    return " ".join(value.split())[:length] if isinstance(value, str) else ""


def parent_from_metadata(metadata, student_email: str) -> tuple[str, str] | None:
    """The parent typed on the registration form, if it is a real address that is not the student's own."""
    if not isinstance(metadata, dict):
        return None
    name, email = _clean(metadata.get("parent_name"), 120), _clean(metadata.get("parent_email"), 254).lower()
    if len(name) < 2 or email == student_email.strip().lower():
        return None
    try:
        validate_email(email)
    except ValidationError:
        return None
    return name, email


def parent_details_complete(metadata, student_email: str) -> bool:
    """The rule Bethuel chose: under 18 must, adults may. The same rule is in frontend/lib/student-registration.ts."""
    if not isinstance(metadata, dict):
        return False
    if metadata.get("is_adult") is True:
        return True
    return metadata.get("is_adult") is False and parent_from_metadata(metadata, student_email) is not None


def save_registered_parent(student: StudentRecord, metadata) -> None:
    """Take the answers from the registration form once. Later changes are made on the website or by staff."""
    if student.is_adult is not None or not parent_details_complete(metadata, student.email):
        return
    parent = parent_from_metadata(metadata, student.email)
    with transaction.atomic():
        adult = metadata["is_adult"]
        if not StudentRecord.objects.filter(pk=student.pk, is_adult=None).update(is_adult=adult):
            student.refresh_from_db(fields=["is_adult"])
            return
        student.is_adult = adult
        if parent:
            ParentContact.objects.get_or_create(student=student, defaults={"name": parent[0], "email": parent[1]})


def _start_again(contact: ParentContact, name: str, email: str) -> None:
    contact.name, contact.email = name, email
    contact.status, contact.token = Status.WAITING, new_token()
    contact.asked_at = contact.confirmed_at = contact.stopped_at = None
    contact.times_asked = 0


def set_parent(student: StudentRecord, name: str, email: str) -> ParentContact:
    name, email = _clean(name, 120), email.strip().lower()
    if email == student.email.strip().lower():
        raise ParentContactError("Give your parent's own email address, not yours.")
    with transaction.atomic():
        StudentRecord.objects.select_for_update().get(pk=student.pk)
        contact = ParentContact.objects.filter(student=student).first()
        if contact is None:
            return ParentContact.objects.create(student=student, name=name, email=email)
        if contact.status == Status.CONFIRMED and not student.is_adult:
            raise ParentContactError("Your parent already gets your reports. Contact Amaris to change their details.")
        if contact.email == email:
            if contact.status == Status.STOPPED:
                raise ParentContactError("This parent stopped the reports. They can start them again from their email.")
            if contact.status != Status.REMOVED:
                contact.name = name
                contact.save(update_fields=["name", "updated_at"])
                return contact
        if contact.addresses_given >= MAX_ADDRESSES:
            raise ParentContactError("This address was changed too many times. Contact Amaris to change it.")
        contact.addresses_given += 1
        _start_again(contact, name, email)
        contact.save()
        return contact


def remove_parent(student: StudentRecord) -> None:
    if not student.is_adult:
        raise ParentContactError("A learner under 18 needs a parent on their account. You can change the details.")
    ParentContact.objects.filter(student=student).exclude(status=Status.STOPPED).update(
        status=Status.REMOVED, token=new_token(), confirmed_at=None, updated_at=timezone.now()
    )


def staff_changed_address(contact: ParentContact) -> None:
    """A parent whose address staff corrected must agree again from the new address."""
    _start_again(contact, contact.name, contact.email.strip().lower())


def answer(contact: ParentContact, *, agrees: bool) -> None:
    now = timezone.now()
    if agrees:
        if contact.status == Status.CONFIRMED:
            return
        contact.status, contact.confirmed_at, contact.stopped_at = Status.CONFIRMED, now, None
    else:
        contact.status, contact.stopped_at = Status.STOPPED, now
    contact.save(update_fields=["status", "confirmed_at", "stopped_at", "updated_at"])


def page_path(contact: ParentContact) -> str:
    return f"/parent-reports/{contact.token}"


def short_name(student: StudentRecord) -> str:
    """Enough for a parent to know their child, and little for a stranger whose address was typed by mistake."""
    return f"{student.first_name} {student.last_name[:1]}.".strip()


def ask_parents() -> int:
    """Send each new parent their link, and one reminder a week later."""
    if not reports_enabled():
        return 0
    now = timezone.now()
    due = ParentContact.objects.filter(
        Q(asked_at=None) | Q(asked_at__lte=now - ASK_AGAIN_AFTER),
        status=Status.WAITING,
        times_asked__lt=MAX_ASKS,
        student__is_active=True,
    )
    asked = 0
    for pk in list(due.values_list("pk", flat=True)[:100]):
        with transaction.atomic():
            contact = due.select_for_update(of=("self",), skip_locked=True).select_related("student").filter(pk=pk)
            parent = contact.first()
            if parent is None:
                continue
            child = short_name(parent.student)
            parent.times_asked += 1
            parent.asked_at = now
            parent.save(update_fields=["times_asked", "asked_at", "updated_at"])
            StudentAlert.objects.create(
                key=f"parent-link:{parent.token}:{parent.times_asked}",
                category="registration",
                recipient=parent.email,
                title=f"Progress reports about {child}"[:200],
                message=(
                    f"Dear {parent.name}, {child} is a student at Amaris Mathematics Academy and gave your name as "
                    "their parent or guardian. Every two weeks we can email you a report of what they did on our "
                    "website: classes, homework, marks, courses, lessons and payments."
                ),
                details=[
                    "We will only send reports after you open the link below and agree. "
                    "You can stop them at any time from the same link.",
                    "If you do not know this student, ignore this email or choose “No, do not send reports”.",
                ],
                href=page_path(parent),
            )
            asked += 1
    return asked
