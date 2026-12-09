"""Seed only the disposable postgres database. No payment or email contacts."""
import json
import os
import re
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection

from content.models import StudentRecord, VideoRequest, VideoRequestDocument
from content.services.video_requests import process_video_request_notification
from content.test_video_requests import MockPayFastGateway


assert connection.settings_dict["HOST"] == "student-e2e-db"
assert connection.settings_dict["NAME"] == "student_e2e"
assert connection.settings_dict["USER"] == "qa"
mode = os.environ.get("QA_MODE", "actors")
user = get_user_model()
if mode == "actors":
    assert not VideoRequest.objects.exists()
    tutor = user.objects.create_user(username="qa-tutor", email=os.environ["TUTOR_QA_EMAIL"], first_name="Fixture")
    tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
    staff = user.objects.create_superuser(username="qa-review", email="qa-review-secret@example.test", password=os.environ["QA_STAFF_PASSWORD"])
    assert staff.is_active and staff.is_superuser and staff.is_staff and staff.has_perm("content.change_videorequest")
    for person in ("OWNER", "OTHER"):
        StudentRecord.objects.create(
            supabase_user_id=uuid.UUID(os.environ[f"{person}_QA_ID"]),
            email=os.environ[f"{person}_QA_EMAIL"], first_name="Fixture", last_name="Student",
        )
    print("QA_DATA " + json.dumps({"actors_seeded": True}))
elif mode in {"review", "ready"}:
    assert VideoRequest.objects.count() == 1
    item = VideoRequest.objects.get(reference=os.environ["QA_REFERENCE"])
    assert str(item.student.supabase_user_id) == os.environ["OWNER_QA_ID"]
    assert item.assigned_tutor.email == os.environ["TUTOR_QA_EMAIL"]
    target = VideoRequest.Status.REVIEW if mode == "review" else VideoRequest.Status.READY
    assert item.status == target and item.video_provider == VideoRequest.VideoProvider.S3
    assert bool(item.video_ready_at) == (mode == "ready")
    assert item.paid_at and item.gateway_verified_at and item.ticket_number
    assert item.video_external_id == os.environ["QA_REVIEW_KEY"]
    assert re.fullmatch(rf"academy-media/videos/requests/{item.pk.hex}/[a-f0-9]{{32}}\.mp4", item.video_external_id)
    print("QA_REVIEW_OK" if mode == "review" else "QA_READY_OK")
else:
    assert mode == "assign"
    reference = os.environ["QA_REFERENCE"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,120}", reference)
    assert VideoRequest.objects.count() == 1
    item = VideoRequest.objects.get(reference=reference)
    assert str(item.student.supabase_user_id) == os.environ["OWNER_QA_ID"]
    assert item.status == VideoRequest.Status.PENDING_PAYMENT
    assert not item.gateway_verified_at and not item.paid_at and not item.ticket_number
    assert item.topic == "Synthetic tutor-requested lesson" and str(item.amount) == "450.00"
    file = VideoRequestDocument.objects.get(request=item)
    assert file.original_name == "qa-support.pdf" and file.content_type == "application/pdf"
    gateway = MockPayFastGateway()
    process_video_request_notification({
        "m_payment_id": item.reference, "pf_payment_id": "QA-REQUESTED-CLIP", "payment_status": "COMPLETE",
        "amount_gross": f"{item.amount:.2f}", "custom_str1": str(item.student.supabase_user_id),
        "custom_str2": item.reference, "signature": "synthetic-browser-fixture",
    }, gateway=gateway)
    item.refresh_from_db()
    assert gateway.calls == 1 and item.gateway_verified_at and item.paid_at and item.ticket_number
    tutor = user.objects.get(username="qa-tutor", email=os.environ["TUTOR_QA_EMAIL"])
    item.assigned_tutor = tutor
    item.status = VideoRequest.Status.TUTOR_ASSIGNED
    item.save(update_fields=("assigned_tutor", "status"))
    print("QA_DATA " + json.dumps({"request_id": str(item.pk), "reference": item.reference}))
