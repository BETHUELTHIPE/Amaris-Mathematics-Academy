"""Create or remove one private, synthetic staging order without a payment provider."""

import os
import re
from decimal import Decimal
from uuid import UUID

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
django.setup()

from django.db import transaction
from django.utils import timezone

from content.models import Course, CourseCategory, Enrollment, Payment, StudentRecord

if str(UUID(USER_ID)) != USER_ID or not re.fullmatch(r"[a-z0-9]{20}", TAG) or ACTION not in {"seed", "cleanup"}:
    raise SystemExit("Unexpected synthetic staging fixture identity")

email = f"library-release-{TAG}@amaris-staging.invalid"
slug = f"library-release-qa-{TAG}"
description = f"Library release QA {TAG}"
reference = f"LIBRARY-RELEASE-QA-{TAG}"

with transaction.atomic():
    if ACTION == "seed":
        student, _ = StudentRecord.objects.get_or_create(
            supabase_user_id=USER_ID,
            defaults={"email": email, "first_name": "Library", "last_name": "QA"},
        )
        if student.email != email:
            raise SystemExit("The staging student identity is not the intended QA fixture")
        category = CourseCategory.objects.create(name=description, slug=slug, is_active=False)
        course = Course.objects.create(
            category=category, title=description, slug=slug, short_description="Private staging QA",
            description="Private synthetic Library release check", curriculum="Synthetic", academic_level="Test",
            price=Decimal("1.00"), status=Course.Status.DRAFT,
        )
        enrollment = Enrollment.objects.create(student=student, course=course, status=Enrollment.Status.ACTIVE)
        now = timezone.now()
        Payment.objects.bulk_create([Payment(
            reference=reference, student=student, course=course, enrollment=enrollment,
            provider=Payment.Provider.PAYFAST, status=Payment.Status.PAID, amount=Decimal("1.00"),
            paid_at=now, gateway_verified_at=now, verification_source="synthetic_staging_library",
        )])
    else:
        student = StudentRecord.objects.filter(supabase_user_id=USER_ID, email=email)
        course = Course.objects.filter(slug=slug, title=description, status=Course.Status.DRAFT)
        Payment.objects.filter(reference=reference, student__in=student, course__in=course).delete()
        Enrollment.objects.filter(student__in=student, course__in=course).delete()
        course.delete()
        CourseCategory.objects.filter(slug=slug, name=description, is_active=False).delete()
        student.delete()

print(f"LIBRARY_QA_FIXTURE_{ACTION.upper()}_VERIFIED", flush=True)
