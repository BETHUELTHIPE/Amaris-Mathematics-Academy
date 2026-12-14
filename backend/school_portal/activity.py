"""Append-only events via verified server-side actors; no submitted content or PII."""

import logging
import os
import re
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from .models import ActivityEvent, LearnerEnrollment, SchoolArtifactDownload, UploadJob
from .validation import is_minor

logger = logging.getLogger(__name__)

STUDENT_EVENTS = {
    "login": "",
    "logout": "",
    "lesson_opened": "lesson",
    "video_watched": "video",
    "video_requested": "video",
    "exercise_attempted": "exercise",
    "exercise_completed": "exercise",
    "assessment_submitted": "assignment",
    "file_uploaded": "assignment",
    "session_attended": "session",
}
TUTOR_EVENTS = {
    "login": "",
    "logout": "",
    "lesson_created": "lesson",
    "student_assigned": "lesson",
    "session_booked": "session",
    "session_attended": "session",
    "session_cancelled": "session",
    "attendance_marked": "session",
    "hours_logged": "session",
}
# Reserved for a trusted, durable attendance fact bound to an exact booking and
# verified actor ID. A booking status or Zoom URL response is not attendance.
# This branch has no provider evidence and identity binding; generic calls fail closed.
UNWIRED_ATTENDANCE_EVENTS = frozenset({"session_attended", "attendance_marked"})
RESULTS = {"", "PASSED", "FAILED", "COMPLETED", "ATTENDED", "CANCELLED", "SUBMITTED"}
SAFE_KEY = {
    "UPLOAD": re.compile(r"school-uploads/schools/[0-9A-Za-z_-]{3,48}/[0-9a-f-]{36}/original\.(?:csv|xlsx)"),
    "REPORT": re.compile(
        r"reports/[0-9]{4}-[0-9]{2}-[0-9]{2}/(?:[0-9a-f-]{36}/)?(?:(?:students_activity|tutors_activity|weekly_summary)\.xlsx|tutors_activity\.csv)"
    ),
}


def _opaque(value):
    if value is None or value == "":
        return ""
    if type(value) is int and 0 < value < 2**63:
        return str(value)
    return str(UUID(str(value)))


def _synthetic_email(email):
    return (email or "").lower().endswith("@example.test")


class ActivityLogger:
    @classmethod
    def learner(cls, *, user, learner, event_type, **metrics):
        event = cls._guarded(
            user=user, learner=learner, role=ActivityEvent.Role.STUDENT, event_type=event_type, **metrics
        )
        if event is not None:
            from .student_ops_services import project_student_activity

            project_student_activity(event)
        return event

    @classmethod
    def learner_session(cls, *, user, event_type):
        if not settings.SCHOOLS_ACTIVITY_ENABLED:
            return None
        try:
            with transaction.atomic():
                learner = (
                    LearnerEnrollment.objects.select_related("school", "upload").filter(account_id=user.pk).first()
                )
                return cls.learner(user=user, learner=learner, event_type=event_type)
        except Exception:
            logger.warning("School activity could not be recorded.")
            return None

    @classmethod
    def tutor(cls, *, user, event_type, **metrics):
        return cls._guarded(user=user, learner=None, role=ActivityEvent.Role.TUTOR, event_type=event_type, **metrics)

    @classmethod
    def _guarded(cls, **values):
        if not settings.SCHOOLS_ACTIVITY_ENABLED:
            return None
        try:
            # Savepoint isolates storage/validation failure from the request's outer transaction.
            with transaction.atomic():
                return cls._record(**values)
        except Exception:
            logger.warning("School activity could not be recorded.")
            return None

    @staticmethod
    def _record(
        *,
        user,
        learner,
        role,
        event_type,
        object_ref=None,
        duration_seconds=None,
        score=None,
        result="",
        students_affected=None,
    ):
        if event_type in UNWIRED_ATTENDANCE_EVENTS:
            return None
        if not user.is_authenticated or not user.pk:
            return None
        if role == ActivityEvent.Role.STUDENT:
            events = STUDENT_EVENTS
            if (
                not learner
                or learner.account_id != user.pk
                or not learner.school.approved_at
                or not learner.school.exam_body_verified_at
                or learner.upload.status != UploadJob.Status.SUCCEEDED
                or learner.upload.school_id != learner.school_id
            ):
                return None
            if is_minor(learner.date_of_birth, as_of=timezone.localdate()) and not (
                learner.upload.confirmed_at
                and learner.upload.confirmed_by_id
                and learner.upload.consent_at
                and learner.upload.consent_version
            ):
                return None
            synthetic = _synthetic_email(learner.school.admin_email) and _synthetic_email(
                learner.learner_email or learner.parent_email
            )
        else:
            events = TUTOR_EVENTS
            if not user.is_active or not user.groups.filter(name="Tutors").exists():
                return None
            synthetic = _synthetic_email(user.email)
        if settings.SCHOOLS_SYNTHETIC_ACTIVITY_ONLY:
            if not (synthetic and settings.SCHOOLS_DEPLOYMENT_ENV == "staging"):
                return None
        elif (
            settings.SCHOOLS_ACTIVITY_DATA_REGION != "af-south-1"
            or os.getenv("AWS_REGION") != "af-south-1"
            or not settings.SCHOOLS_ACTIVITY_RESIDENCY_VERIFIED
        ):
            return None
        if event_type not in events or result not in RESULTS:
            return None
        ref = _opaque(object_ref)
        if bool(events[event_type]) != bool(ref):
            return None
        if duration_seconds is not None and (type(duration_seconds) is not int or not 0 <= duration_seconds <= 86400):
            return None
        if students_affected is not None and (
            role != ActivityEvent.Role.TUTOR
            or type(students_affected) is not int
            or not 0 <= students_affected <= 100000
        ):
            return None
        if score is not None:
            try:
                score = Decimal(str(score))
            except InvalidOperation:
                return None
            if not score.is_finite() or not 0 <= score <= 100:
                return None
            score = score.quantize(Decimal("0.01"))
        return ActivityEvent.objects.create(
            user=user,
            learner=learner,
            role=role,
            event_type=event_type,
            object_type=events[event_type],
            object_ref=ref,
            duration_seconds=duration_seconds,
            score=score,
            result=result,
            students_affected=students_affected,
        )


def record_download(*, user, kind, object_ref, storage_key):
    """Record approved issuance, not proof the recipient downloaded the object."""
    matcher = SAFE_KEY.get(kind)
    if (
        not user.is_authenticated
        or not user.is_active
        or not user.is_staff
        or not bool(getattr(user, "is_verified", lambda: False)())
        or (kind == SchoolArtifactDownload.Kind.REPORT and not user.is_superuser)
        or not matcher
        or not matcher.fullmatch(storage_key)
    ):
        raise PermissionDenied
    return SchoolArtifactDownload.objects.create(
        actor=user, kind=kind, object_ref=_opaque(object_ref), storage_key=storage_key
    )
