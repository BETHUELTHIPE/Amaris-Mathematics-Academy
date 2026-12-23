"""Database predicate used for paid course enrollment access."""

from django.db.models import Exists, OuterRef

from content.models import Payment


def verified_course_purchase():
    return Exists(
        Payment.objects.filter(
            student_id=OuterRef("student_id"),
            course_id=OuterRef("course_id"),
            status=Payment.Status.PAID,
            gateway_verified_at__isnull=False,
            amount__gt=0,
        )
    )
