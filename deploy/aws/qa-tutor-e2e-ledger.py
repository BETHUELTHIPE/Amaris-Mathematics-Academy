"""Seed and verify disposable PostgreSQL rows, never a staging or production ledger."""
from datetime import timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import uuid

from django.contrib.auth.models import Group
from django.db import connection
from django.utils import timezone
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.library_models import LibraryResource
from content.test_tutor_finance import ProductionTutorFinanceTests
from content.tutor_academic_models import TutorAcademicRecord
from content.tutor_finance_models import TutorPayout
from content.tutor_personnel_models import TutorPersonnelRecord
from content.tutor_finance_tasks import email_tutor_payout_receipt
from django.core import mail
from django.core.files.storage import storages

ACCOUNT_NAME = "qa-e2e-tutor"
FILE_TEXT = b"Amaris QA worksheet. Solve 2x + 2 = 8.\n"


def require_local():
    assert connection.settings_dict["HOST"] == "tutor-e2e-db"
    assert connection.settings_dict["NAME"] == "tutor_e2e"
    assert connection.settings_dict["USER"] == "qa"


def seed():
    assert not TutorPayout.objects.exists()
    fixture = ProductionTutorFinanceTests()
    fixture.setUp()
    tutor = fixture.tutor
    tutor.email = os.environ["QA_TUTOR_EMAIL"].strip().lower()
    tutor.username = ACCOUNT_NAME
    tutor.save(update_fields=["email","username"])
    group,_ = Group.objects.get_or_create(name="Tutors")
    tutor.groups.add(group)
    payout, admin, form = fixture.manual_eft_fixture()
    admin.set_password(os.environ["QA_ADMIN_PASSWORD"])
    admin.save(update_fields=["password"])
    record = TutorPersonnelRecord.objects.create(
        tutor=tutor,issued_by=admin,kind="contract",status="offered",
        body="Synthetic Amaris contract. This document has no legal effect.",
    )
    start=timezone.now()-timedelta(hours=4)
    slot=TutorAvailabilitySlot.objects.create(tutor=tutor,programme="caps",subject="mathematics",
        level="Grade 12",starts_at=start,ends_at=start+timedelta(hours=1),
        zoom_join_url="https://us02web.zoom.us/j/12345678901")
    student=StudentRecord.objects.create(supabase_user_id=uuid.uuid4(),email="fake.student@example.test",first_name="Synthetic",last_name="Student")
    LiveClassBooking.objects.create(reference="E2E-ACADEMIC-QA",idempotency_key="E2E-ACADEMIC-QA",
        student=student,slot=slot,programme=slot.programme,subject=slot.subject,level=slot.level,
        topic="Synthetic algebra booking",amount=250,status=LiveClassBooking.Status.CONFIRMED,gateway_verified_at=start)
    when=timezone.localtime(timezone.now()+timedelta(days=9)).replace(hour=14,minute=0).strftime("%Y-%m-%dT%H:%M")
    recdate=timezone.localdate()+timedelta(days=14)
    print("QA_DATA "+json.dumps({"payout":payout.pk,"reference":str(record),"settled_at":form["confirmed_at"],
        "start":when,"leave":recdate.isoformat(),"return":(recdate+timedelta(days=2)).isoformat()}))


def verify():
    slot,=TutorAvailabilitySlot.objects.filter(zoom_join_url="https://us02web.zoom.us/j/90000000001")
    assert slot.tutor.username==ACCOUNT_NAME and not slot.is_active
    assert slot.ends_at-slot.starts_at==timedelta(hours=3)
    academic=TutorAcademicRecord.objects.get(booking__reference="E2E-ACADEMIC-QA")
    assert academic.score==86 and academic.attendance=="attended" and academic.homework=="submitted"
    resource=LibraryResource.objects.get(title="QA algebra worksheet")
    assert not resource.is_published and resource.uploaded_by.username==ACCOUNT_NAME
    assert resource.file.open("rb").read()==FILE_TEXT
    rows={row.kind:row for row in TutorPersonnelRecord.objects.all()}
    assert set(rows)=={"contract","leave","resignation"}
    assert rows["contract"].status=="accepted"
    for row in rows.values():
        assert row.tutor.username==ACCOUNT_NAME and row.submitted_at
        assert bytes(row.pdf).startswith(b"%PDF-")
        assert sha256(bytes(row.pdf)).hexdigest()==row.sha256
    payout=TutorPayout.objects.get(provider_reference="BANK-EFT-12345")
    assert payout.earning.tutor.username==ACCOUNT_NAME and payout.recorded_by_id
    assert email_tutor_payout_receipt.run()==1
    assert email_tutor_payout_receipt.run()==0
    assert len(mail.outbox)==1
    assert mail.outbox[0].to==[payout.earning.tutor.email]
    assert "Amaris Mathematics Academy" in mail.outbox[0].alternatives[0].content
    print("PASS: PostgreSQL proves slot edit/pause, academic changes, hidden Library file bytes, all three PDF personnel records, and exactly one synthetic letterhead payment confirmation.")


require_local()
{"seed": seed,"verify":verify}[os.environ["QA_LEDGER_MODE"]]()
