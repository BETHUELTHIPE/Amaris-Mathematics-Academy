"""Only project existing, accepted school learner activity into student records."""

import logging
from uuid import UUID

from django.apps import apps
from django.db import transaction
from django.db.models import Avg, Max, Q, Sum

from .models import ActivityEvent, LearnerEnrollment
from .student_ops_models import StudentAccessEvent, StudentActivityProfile, StudentLessonView
from .tutor_ops_models import TutorAssignment, TutorLesson, TutorStudentProgress

logger = logging.getLogger(__name__)


def _tutor_lesson_for(student_id, ref, when):
    try:
        ident = UUID(ref)
    except (TypeError, ValueError):
        return None
    lesson = TutorLesson.objects.active().filter(pk=ident, status="published", published_at__lte=when).first()
    if lesson is None:
        return None
    assigned = (
        TutorAssignment.objects.active()
        .filter(
            student_id=student_id,
            tutor_id=lesson.tutor_id,
            grade_id=lesson.grade_id,
            subject=lesson.subject,
            assigned_at__lte=when,
        )
        .filter(Q(unassigned_at__isnull=True) | Q(unassigned_at__gt=when))
    )
    return lesson if assigned.exists() else None


def project_student_activity(event):
    if (
        event is None
        or event.role != ActivityEvent.Role.STUDENT
        or not event.learner_id
        or event.event_type not in {"login", "logout", "lesson_opened"}
    ):
        return None
    try:
        with transaction.atomic():
            # Serialize projections for one learner, re-check the authenticated link,
            # and prevent progress records from being made for a different account.
            student = (
                LearnerEnrollment.objects.select_for_update()
                .filter(pk=event.learner_id, account_id=event.user_id)
                .first()
            )
            if student is None:
                return None
            profile, _ = StudentActivityProfile.objects.get_or_create(student=student)
            if profile.deleted_at or profile.status_override in {"suspended", "left"}:
                return None
            if event.event_type in {"login", "logout"}:
                recorded, created = StudentAccessEvent.objects.get_or_create(
                    source_event=event,
                    defaults={"student": student, "event_type": event.event_type, "occurred_at": event.occurred_at},
                )
                if (
                    created
                    and event.event_type == "login"
                    and (profile.last_login_at is None or profile.last_login_at < event.occurred_at)
                ):
                    profile.last_login_at = event.occurred_at
                    profile.save(update_fields=("last_login_at", "updated_at"))
                return recorded
            if event.object_type != "lesson":
                return None
            ref = event.object_ref
            lesson = _tutor_lesson_for(student.pk, ref, event.occurred_at)
            academy = None
            if lesson is None and ref.isascii() and ref.isdecimal() and len(ref) <= 19 and int(ref) < 2**63:
                # The existing school Academy route emits this event only after
                # validating course/lesson access. An open does not prove completion.
                academy = apps.get_model("content", "Lesson").objects.filter(pk=int(ref), is_published=True).first()
            if lesson is None and academy is None:
                return None
            view, created = StudentLessonView.objects.get_or_create(
                source_event=event,
                defaults={
                    "student": student,
                    "lesson": lesson,
                    "academy_lesson": academy,
                    "opened_at": event.occurred_at,
                    "duration_seconds": event.duration_seconds,
                },
            )
            if created and lesson:
                progress, _ = TutorStudentProgress.objects.active().get_or_create(
                    student=student,
                    lesson=lesson,
                    defaults={"status": "in_progress"},
                )
                if progress.status == "not_started":
                    progress.status = "in_progress"
                if progress.last_activity_at is None or event.occurred_at > progress.last_activity_at:
                    progress.last_activity_at = event.occurred_at
                if event.duration_seconds is not None:
                    progress.time_spent_seconds += event.duration_seconds
                progress.save(update_fields=("status", "last_activity_at", "time_spent_seconds", "updated_at"))
            return view
    except Exception:
        logger.warning("Student activity projection unavailable.")
        return None


def subject_progress(student, subject):
    """Rebuild a school learner's assigned-subject summary from current, non-deleted records."""
    from django.utils import timezone

    now = timezone.now()
    assignments = (
        TutorAssignment.objects.active()
        .filter(
            student=student,
            subject=subject,
            grade_id=student.grade_id,
            assigned_at__lte=now,
        )
        .filter(Q(unassigned_at__isnull=True) | Q(unassigned_at__gt=now))
    )
    lessons = TutorLesson.objects.active().filter(
        tutor_id__in=assignments.values("tutor_id"),
        grade_id=student.grade_id,
        subject=subject,
        status="published",
        published_at__lte=now,
    )
    events = TutorStudentProgress.objects.active().filter(student=student, lesson__in=lessons)
    totals = events.aggregate(
        average_score=Avg("score"),
        total_time_seconds=Sum("time_spent_seconds"),
        last_activity_at=Max("last_activity_at"),
    )
    return {
        "student_id": student.pk,
        "subject": subject,
        "lessons_completed": events.filter(status="completed").count(),
        "lessons_total": lessons.count(),
        "average_score": totals["average_score"],
        "total_time_seconds": totals["total_time_seconds"] or 0,
        "last_activity_at": totals["last_activity_at"],
    }
