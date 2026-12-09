"""Synthetic student records, created only on disposable PostgreSQL."""
from datetime import timedelta
from decimal import Decimal
import json
import os
import uuid
from hashlib import sha256

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import connection
from django.utils import timezone

from content.library_models import LibraryResource
from content.models import CourseModule, Enrollment, Lesson, LiveClassBooking, Payment, TutorAvailabilitySlot, VideoRequest
from content.services.payments import create_checkout, process_payfast_notification
from content.services.invoices import archive_invoice_pdf
from content.test_payments import MockPayFastGateway, PayFastPaymentAuthorityTests
from content.tutor_academic_models import TutorAcademicRecord

LIBRARY=b"Amaris synthetic Library worksheet.\n"
HOMEWORK=b"Amaris synthetic student homework.\n"


def require_local():
    assert connection.settings_dict["HOST"]=="student-e2e-db"
    assert connection.settings_dict["NAME"]=="student_e2e"
    assert connection.settings_dict["USER"]=="qa"


def seed():
    assert not Payment.objects.exists()
    fixture=PayFastPaymentAuthorityTests()
    fixture.setUp()
    # Recreate the pending course checkout with the two real, disposable Auth UUIDs.
    Payment.objects.filter(student=fixture.student).delete()
    for label, student in (("OWNER",fixture.student),("OTHER",fixture.other_student)):
        student.email=os.environ[f"{label}_QA_EMAIL"].lower()
        student.supabase_user_id=uuid.UUID(os.environ[f"{label}_QA_ID"])
        student.save(update_fields=["email","supabase_user_id"])
    fixture.checkout=create_checkout(student=fixture.student,course=fixture.course,idempotency_key="student-browser-course-qa")
    payload=fixture.callback()
    process_payfast_notification(payload,gateway=MockPayFastGateway())
    paid=Payment.objects.get(reference=fixture.checkout.payment_reference)
    assert paid.status=="paid" and paid.gateway_verified_at and paid.invoice.invoice_number
    module=CourseModule.objects.create(course=fixture.course,title="Synthetic module",is_published=True,order=1)
    lesson=Lesson.objects.create(module=module,title="Synthetic private differentiation lesson",slug="qa-differentiation",
        summary="Practice derivatives privately.",lesson_body="Differentiate x².",duration_minutes=12,is_published=True)
    tutor=get_user_model().objects.create_user(username="qa-student-dashboard-tutor",first_name="Synthetic Tutor")
    now=timezone.now()
    start=now+timedelta(hours=26)
    slot=TutorAvailabilitySlot.objects.create(tutor=tutor,programme="caps",subject="mathematics",level="Grade 12",
          starts_at=start,ends_at=start+timedelta(hours=1),zoom_join_url="https://us02web.zoom.us/j/90000000003")
    booking=LiveClassBooking.objects.create(student=fixture.student,slot=slot,reference="QA-STUDENT-CLASS",idempotency_key="qa-student-class",
          programme=slot.programme,subject=slot.subject,level=slot.level,topic="Synthetic student live class",
          status="confirmed",paid_at=now,gateway_verified_at=now,amount=Decimal("250"),provider_reference="QA-CLASS-PROVIDER",
          confirmation_sent_at=now,reminder_sent_at=now,invoice_number="QA-CLASS-INVOICE")
    assert archive_invoice_pdf(booking).startswith(b"%PDF-")
    TutorAcademicRecord.objects.create(booking=booking,recorded_by=tutor,homework="assigned")
    video=VideoRequest.objects.create(student=fixture.student,reference="QA-STUDENT-VIDEO",idempotency_key="qa-student-video",
          programme="caps",subject="mathematics",level="Grade 12",topic="Synthetic queued trigonometry video",
          request_type="chapter_topic",status="queued",amount=Decimal("450"),paid_at=now,gateway_verified_at=now,
          queue_entered_at=now,confirmation_sent_at=now,ticket_number="QA-VIDEO-TICKET",invoice_number="QA-VIDEO-INVOICE")
    assert archive_invoice_pdf(video).startswith(b"%PDF-")
    private=VideoRequest.objects.create(student=fixture.other_student,reference="QA-OTHER-VIDEO",idempotency_key="qa-other-video",
          programme="caps",subject="mathematics",level="Grade 12",topic="Synthetic other student's private request",
          request_type="chapter_topic",status="queued",amount=Decimal("450"),paid_at=now,gateway_verified_at=now,
          queue_entered_at=now,confirmation_sent_at=now,ticket_number="QA-OTHER-TICKET")
    sample=open("/tmp/qa-sample.mp4","rb").read()
    key=storages["student_private"].save("qa-requested/lesson.mp4",ContentFile(sample))
    for is_paid in (True,False):
        marker="READY" if is_paid else "UNPAID"
        candidate=VideoRequest.objects.create(student=fixture.student,reference=f"QA-{marker}-VIDEO",idempotency_key=f"qa-{marker}",
            programme="caps",subject="mathematics",level="Grade 12",topic=f"Synthetic {marker} protected video lesson",
            request_type="chapter_topic",status="ready",amount=Decimal("450"),paid_at=now if is_paid else None,
            gateway_verified_at=now if is_paid else None,queue_entered_at=now if is_paid else None,
            ticket_number=f"QA-{marker}-TICKET" if is_paid else "",video_ready_at=now,video_provider="direct",video_external_id=key)
        if is_paid:
            ready=candidate
    public=LibraryResource.objects.create(title="QA integration worksheet",subject="Mathematics",level="Grade 12",
          resource_type="worksheet",file=ContentFile(LIBRARY,name="qa-library.txt"),sharing_permitted=True,is_published=True)
    hidden=LibraryResource.objects.create(title="QA unpublished worksheet",subject="Mathematics",level="Grade 12",
          resource_type="worksheet",file=ContentFile(b"Unpublished QA only.",name="qa-unpublished.txt"),sharing_permitted=True,is_published=False)
    print("QA_DATA "+json.dumps({
      "course":fixture.course.title,"course_slug":fixture.course.slug,"lesson":lesson.title,
      "paid_ref":paid.reference,"booking":booking.reference,"topic":booking.topic,"video":video.reference,
      "ready_video":ready.reference,"ready_topic":ready.topic,"unpaid_video":"QA-UNPAID-VIDEO","video_sha256":sha256(sample).hexdigest(),"video_topic":video.topic,"other_video":private.reference,"other_topic":private.topic,"hidden":str(hidden.pk)
    }))


def verify():
    payment=Payment.objects.get(status="paid")
    assert payment.gateway_verified_at and payment.invoice.invoice_number
    enrollment=Enrollment.objects.get(student=payment.student,course=payment.course)
    assert enrollment.last_lesson_id and enrollment.progress_percent>=1
    booking=LiveClassBooking.objects.get(reference="QA-STUDENT-CLASS")
    record=TutorAcademicRecord.objects.get(booking=booking)
    assert record.homework=="submitted" and record.homework_sha256==sha256(HOMEWORK).hexdigest()
    assert record.homework_file.open("rb").read()==HOMEWORK
    print("PASS: saved lesson, invoice, owner-only course and exact submitted homework bytes matched PostgreSQL/private storage.")


require_local()
{"seed":seed,"verify":verify}[os.environ["QA_MODE"]]()
