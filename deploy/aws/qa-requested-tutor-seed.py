"""Seed only the disposable postgres database. No payment or email contacts."""
import json
import os
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection

from content.models import StudentRecord, VideoRequest
from content.services.video_requests import create_video_request_checkout, process_video_request_notification
from content.test_video_requests import MockPayFastGateway


assert connection.settings_dict["HOST"] == "student-e2e-db"
assert connection.settings_dict["NAME"] == "student_e2e"
assert connection.settings_dict["USER"] == "qa"
assert not VideoRequest.objects.exists()
user = get_user_model()
tutor = user.objects.create_user(username="qa-tutor", email=os.environ["TUTOR_QA_EMAIL"], first_name="Fixture")
tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
user.objects.create_superuser(username="qa-review", email="qa-review-secret@example.test", password=os.environ["QA_STAFF_PASSWORD"])
for person in ("OWNER", "OTHER"):
    student = StudentRecord.objects.create(
        supabase_user_id=uuid.UUID(os.environ[f"{person}_QA_ID"]),
        email=os.environ[f"{person}_QA_EMAIL"], first_name="Fixture", last_name="Student",
    )
    if person == "OWNER":
        buyer = student
checkout = create_video_request_checkout(
    student=buyer, programme="caps", subject="mathematics", level="Grade 12",
    topic="Synthetic tutor-requested lesson", request_type="chapter_topic",
    instructions="", explanation_style="", preferred_duration_minutes=60, idempotency_key="browser-video-fixture",
)
item = VideoRequest.objects.get(reference=checkout.request_reference)
process_video_request_notification({
    "m_payment_id": item.reference, "pf_payment_id": "QA-REQUESTED-CLIP", "payment_status": "COMPLETE",
    "amount_gross": f"{item.amount:.2f}", "custom_str1": str(item.student.supabase_user_id),
    "custom_str2": item.reference, "signature": "synthetic-browser-fixture",
}, gateway=MockPayFastGateway())
item.refresh_from_db()
assert item.gateway_verified_at and item.paid_at and item.ticket_number
item.assigned_tutor = tutor
item.status = VideoRequest.Status.TUTOR_ASSIGNED
item.save(update_fields=("assigned_tutor", "status"))
print("QA_DATA " + json.dumps({"request_id": str(item.pk), "reference": item.reference}))
