"""Owner contact nomination and recipient resolution. This module never sends mail."""

from datetime import timedelta
from typing import NamedTuple
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from .math_guardian_models import MathTutorGuardianAuthorization as Authorization
from .math_tutor_views import paid_access
from .models import StudentRecord
from .student_views import StudentAPIView


class GuardianRecipient(NamedTuple):
    authorization_id: UUID
    email: str


def nominations_enabled():
    return getattr(settings, "AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED", False)


def guardian_recipient(student_id, *, correction_notice=False):
    """Resolve fresh at dispatch. Never store the address in an Airflow payload or outbox."""
    if not nominations_enabled() or not getattr(settings, "AMARIS_MATH_GUARDIAN_REPORTS_ENABLED", False):
        return None
    student = StudentRecord.objects.filter(pk=student_id, is_active=True).first()
    if student is None or not paid_access(student):
        return None
    eligible = (
        _open(student.pk)
        .filter(
            basis__in=Authorization.Basis.values,
            evidence_ref__isnull=False,
            expires_at__gt=timezone.now(),
            reviewed_at__isnull=False,
            reviewed_by__is_active=True,
            reviewed_by__is_superuser=True,
        )
        .exclude(email="")
    )
    if correction_notice:
        eligible = eligible.filter(correction_notices_allowed=True)
    row = eligible.first()
    if row is None or row.email.casefold() == student.email.casefold():
        return None
    return GuardianRecipient(row.pk, row.email)


def _open(student_id):
    return Authorization.objects.filter(student_id=student_id, closed_at__isnull=True)


def _close(student_id):
    _open(student_id).update(closed_at=timezone.now(), email="")


@transaction.atomic
def set_contact(student_id, email):
    student = StudentRecord.objects.select_for_update().get(pk=student_id, is_active=True)
    if email.casefold() == student.email.casefold():
        raise ValidationError({"email": "Enter a separate parent or guardian email address."})
    current = _open(student.pk).first()
    if (
        current is not None
        and current.email == email
        and (current.expires_at is None or current.expires_at > timezone.now())
    ):
        return current
    _close(student.pk)
    return Authorization.objects.create(student=student, email=email)


@transaction.atomic
def revoke_contact(student_id):
    StudentRecord.objects.select_for_update().get(pk=student_id)
    _close(student_id)


@transaction.atomic
def approve_contact(authorization_id, reviewer, basis, evidence_ref, days, *, correction_notices_allowed=False):
    if not nominations_enabled():
        raise DjangoValidationError("Guardian nominations are disabled.")
    if not reviewer.is_active or not reviewer.is_superuser:
        raise DjangoValidationError("Only an active superuser can authorize sharing.")
    if basis not in Authorization.Basis.values or not isinstance(evidence_ref, UUID) or not 1 <= days <= 180:
        raise DjangoValidationError("A valid basis, private evidence reference and 1–180 days are required.")
    student_id = Authorization.objects.filter(pk=authorization_id).values_list("student_id", flat=True).first()
    if student_id is None:
        raise DjangoValidationError("Current nomination not found.")
    student = StudentRecord.objects.select_for_update().get(pk=student_id)
    row = _open(student.pk).filter(pk=authorization_id, reviewed_at__isnull=True).first()
    if not student.is_active or row is None or not row.email or row.email.casefold() == student.email.casefold():
        raise DjangoValidationError("No eligible unreviewed nomination at that ID.")
    now = timezone.now()
    row.basis = basis
    row.evidence_ref = evidence_ref
    row.reviewed_by = reviewer
    row.reviewed_at = now
    row.expires_at = now + timedelta(days=days)
    row.correction_notices_allowed = correction_notices_allowed is True
    row.save(
        update_fields=(
            "basis",
            "evidence_ref",
            "reviewed_by",
            "reviewed_at",
            "expires_at",
            "correction_notices_allowed",
        )
    )
    return row


class GuardianContactInput(serializers.Serializer):
    email = serializers.EmailField(max_length=254)


class GuardianContactOutput(serializers.Serializer):
    status = serializers.ChoiceField(choices=("not_set", "pending_review", "authorized", "expired"))
    authorization_id = serializers.UUIDField(allow_null=True)
    email = serializers.EmailField(allow_null=True)


def _response(row):
    status = "not_set"
    if row:
        status = "pending_review"
        if row.reviewed_at:
            status = (
                "authorized"
                if row.expires_at
                and row.expires_at > timezone.now()
                and row.reviewed_by
                and row.reviewed_by.is_active
                and row.reviewed_by.is_superuser
                else "expired"
            )
    return Response(
        {"status": status, "authorization_id": row.pk if row else None, "email": row.email if row else None}
    )


class GuardianContactView(StudentAPIView):
    parser_classes = [JSONParser]

    @extend_schema(responses=GuardianContactOutput)
    def get(self, request):
        if not nominations_enabled():
            raise NotFound()
        return _response(_open(self.student.pk).first())

    @extend_schema(request=GuardianContactInput, responses=GuardianContactOutput)
    def put(self, request):
        if not nominations_enabled():
            raise NotFound()
        if not paid_access(self.student):
            raise PermissionDenied("This feature is for paid learners.")
        form = GuardianContactInput(data=request.data)
        form.is_valid(raise_exception=True)
        return _response(set_contact(self.student.pk, form.validated_data["email"]))

    @extend_schema(responses={204: None})
    def delete(self, request):
        # Withdrawal remains available after a lapse in payment or switch-off.
        revoke_contact(self.student.pk)
        return Response(status=204)
