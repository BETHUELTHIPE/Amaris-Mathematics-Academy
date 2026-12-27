"""Tell the super admin about every tutor booking and keep each email.

The email is written in the same transaction as the booking event, so none can be missed.
A scheduled job sends it and then saves a private copy to S3.
"""

from __future__ import annotations

from collections.abc import Callable
from email.utils import format_datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.urls import reverse
from django.utils import timezone

from content.models import BookingAdminEmail, LiveClassBooking

from .official_letterhead import official_letterhead_email

Event = BookingAdminEmail.Event


def _time(moment) -> str:
    return f"{timezone.localtime(moment):%A, %d %B %Y at %H:%M} SAST"


def record_booking_event(booking: LiveClassBooking, event: str) -> BookingAdminEmail:
    student, slot = booking.student, booking.slot
    student_name = f"{student.first_name} {student.last_name}".strip()
    tutor = slot.tutor_display_name
    when = _time(slot.starts_at)
    outcome, subject = {
        Event.BOOKED: (f"{student_name} booked {tutor}. The tutor has not answered yet.", f"{tutor} was booked"),
        Event.ACCEPTED: (f"{tutor} ACCEPTED the booking. The student can now pay.", f"{tutor} accepted a booking"),
        Event.DECLINED: (f"{tutor} DECLINED the booking.", f"{tutor} declined a booking"),
        Event.UNANSWERED: (f"{tutor} did not answer in time, so the booking ended.", f"{tutor} did not answer"),
    }[Event(event)]
    lines = [outcome]
    if event == Event.DECLINED:
        lines.append(f"Reason for declining: {booking.decline_reason}")
    if event == Event.BOOKED:
        lines.append(f"The tutor must answer by: {_time(booking.hold_expires_at)}")
    elif booking.tutor_answered_at:
        lines.append(f"Answered: {_time(booking.tutor_answered_at)}")
    lines += [
        "",
        "SCHOOL TEACHER" if student.is_teacher else "STUDENT",
        f"Name: {student_name}",
        f"Email: {student.email}",
        f"Mobile: {student.mobile or 'Not provided'}",
        *(
            [
                f"School: {student.institution or 'Not provided'}",
                f"Teaches: {student.teaching_subjects or 'Not provided'}",
                f"Grades: {student.teaching_grades or 'Not provided'}",
            ]
            if student.is_teacher
            else []
        ),
        "",
        "TUTOR",
        f"Name: {tutor}",
        f"Email: {slot.tutor.email or 'Not provided'}",
        "",
        "CLASS",
        f"Date and time: {when}",
        f"Duration: {slot.duration_hours} hour(s)",
        f"Class: {booking.get_programme_display()} {booking.get_subject_display()}, {booking.level}",
        f"Topic: {booking.topic}",
        f"Amount: R{booking.amount:.2f}",
        f"Booking reference: {booking.reference}",
    ]
    if base := settings.TUTOR_APPLICATION_ADMIN_BASE_URL.rstrip("/"):
        lines += [
            "",
            f"Open in Amaris admin: {base}{reverse('admin:content_liveclassbooking_change', args=[booking.pk])}",
        ]
    email, _ = BookingAdminEmail.objects.get_or_create(
        booking=booking,
        event=event,
        defaults={"subject": " ".join(f"{subject}: {when}".split())[:255], "body": "\n".join(lines)},
    )
    return email


def super_admin_addresses(fallback: Callable[[], str]) -> list[str]:
    addresses = {
        address.strip().lower()
        for address in get_user_model()
        .objects.filter(is_active=True, is_superuser=True)
        .exclude(email="")
        .values_list("email", flat=True)
    }
    return sorted(addresses) or [address for address in [fallback()] if address]


def _message(email: BookingAdminEmail, to: list[str]):
    return official_letterhead_email(
        subject=email.subject,
        heading=email.get_event_display(),
        body_lines=email.body.splitlines(),
        reference=email.booking.reference,
        to=to,
    )


def send_booking_email(email: BookingAdminEmail, fallback: Callable[[], str]) -> None:
    recipients = super_admin_addresses(fallback)
    if not recipients:
        raise OSError("No super admin email address.")
    if _message(email, recipients).send(fail_silently=False) != 1:
        raise OSError("The mail server did not accept the booking email.")
    email.recipients = ", ".join(recipients)


def save_email_copy(email: BookingAdminEmail, _fallback: Callable[[], str]) -> None:
    """Save the email as a file any mail program can open."""
    message = _message(email, email.recipients.split(", "))
    message.extra_headers["Date"] = format_datetime(email.sent_at or timezone.now())
    created = timezone.localtime(email.created_at)
    key = f"booking-emails/{created:%Y/%m}/{email.booking.reference}-{email.event}.eml"
    email.s3_key = storages["booking_emails"].save(key, ContentFile(message.message().as_bytes()))
