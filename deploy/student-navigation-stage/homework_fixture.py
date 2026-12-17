"""Staging-only synthetic booking, independent S3 readback, and cleanup."""
import hashlib
import re
from datetime import timedelta
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import urlopen
from uuid import UUID

import boto3
import django
inherit_staging_gunicorn()
django.setup()
from django.contrib.auth import get_user_model
from django.core.files.storage import storages
from django.db import transaction
from django.utils import timezone
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.tutor_academic_models import TutorAcademicRecord

assert ACTION in {"prepare", "readback", "cleanup"}
assert re.fullmatch("[0-9a-f]{20}", TAG)
assert set(IDS) <= {"owner", "other"} and all(str(UUID(x)) == x for x in IDS.values())
assert boto3.client("sts", region_name="eu-north-1").get_caller_identity()["Account"] == "110156539003"
reference = "QA-HOMEWORK-" + TAG
username = "qa-homework-" + TAG
filename = username + ".txt"
expected = hashlib.sha256(("Synthetic Amaris staging homework " + TAG + "\n").encode()).hexdigest()
def mail(role):
    expected_tag = TAG if role == "owner" else OTHER_TAG
    assert re.fullmatch("[0-9a-f]{20}", expected_tag)
    return f"student-navigation-{expected_tag}@amaris-staging.invalid"
def account_student(role):
    row = StudentRecord.objects.select_for_update().filter(supabase_user_id=IDS[role]).first()
    if row is not None:
        assert row.email == mail(role)
    return row
def private_store():
    primary = storages["homework_primary"]
    assert primary.__class__.__name__ == "HomeworkPrimaryS3Storage", "AWS_PRIMARY_NOT_CONFIGURED"
    assert "staging" in primary.bucket_name.lower(), "NON_STAGING_STORAGE"
    assert urlsplit(primary.endpoint_url).hostname == "s3.eu-north-1.amazonaws.com", "NON_AWS_ENDPOINT"
    return primary
if ACTION == "prepare":
    try:
        private_store()
    except AssertionError as exc:
        print("STUDENT_HOMEWORK_PREFLIGHT_BLOCKED", str(exc), flush=True)
        raise SystemExit(2)
    with transaction.atomic():
        assert set(IDS) == {"owner", "other"}
        assert not LiveClassBooking.objects.filter(reference=reference).exists()
        User = get_user_model()
        assert not User.objects.filter(username=username).exists()
        now = timezone.now()
        tutor = User.objects.create_user(username=username, email=mail("other"), first_name="Synthetic", last_name="Homework", is_active=False)
        owner = account_student("owner") or StudentRecord.objects.create(supabase_user_id=IDS["owner"], email=mail("owner"), first_name="Staging", last_name="Student")
        slot = TutorAvailabilitySlot.objects.create(tutor=tutor, programme="caps", subject="mathematics", level="Grade 10", starts_at=now-timedelta(days=8), ends_at=now-timedelta(days=8)+timedelta(hours=1), is_active=False)
        booking = LiveClassBooking.objects.create(reference=reference, idempotency_key="qa-homework-"+TAG, student=owner, slot=slot, programme="caps", subject="mathematics", level="Grade 10", topic="Synthetic homework upload", amount=0, status="completed", gateway_verified_at=now, confirmation_sent_at=now, tutor_confirmation_sent_at=now, admin_confirmation_sent_at=now, reminder_sent_at=now)
        TutorAcademicRecord.objects.create(booking=booking, recorded_by=tutor, homework="assigned")
else:
    with transaction.atomic():
        owner = account_student("owner") if "owner" in IDS else None
        booking = LiveClassBooking.objects.select_for_update().filter(reference=reference).first()
        if booking:
            assert owner and booking.student_id == owner.pk and booking.slot.tutor.username == username and booking.amount == 0 and not booking.paid_at
            rec = TutorAcademicRecord.objects.select_for_update().get(booking=booking)
            assert rec.recorded_by_id == booking.slot.tutor_id
            if rec.homework_file:
                assert rec.homework_original_name == filename and rec.homework_sha256 == expected
                key = rec.homework_file.name
                assert re.fullmatch(r"homework/[a-f0-9]{32}\.txt", key)
                primary = private_store()
                full = primary._normalize_name(key)
                client = primary.connection.meta.client
                if ACTION == "readback":
                    obj = client.get_object(Bucket=primary.bucket_name, Key=full, ExpectedBucketOwner="110156539003")
                    payload = obj["Body"].read(512)
                    assert int(obj["ContentLength"]) == len(payload) and hashlib.sha256(payload).hexdigest() == expected
                    try:
                        with urlopen("https://s3.eu-north-1.amazonaws.com/" + primary.bucket_name + "/" + quote(full), timeout=9):
                            raise RuntimeError("Anonymous S3 read returned success")
                    except HTTPError as error:
                        assert error.code in (401, 403, 404), error.code
                    print("STUDENT_HOMEWORK_AWS_BYTES_AND_ANONYMOUS_DENIAL_VERIFIED", flush=True)
                else:
                    from botocore.exceptions import ClientError
                    try:
                        head = client.head_object(Bucket=primary.bucket_name, Key=full, ExpectedBucketOwner="110156539003")
                    except ClientError as error:
                        assert error.response["Error"]["Code"] in {"404", "NotFound", "NoSuchKey"}
                    else:
                        version = head.get("VersionId")
                        if version and version != "null":
                            try:
                                client.delete_object(Bucket=primary.bucket_name, Key=full, VersionId=version, ExpectedBucketOwner="110156539003")
                            except ClientError:
                                primary.delete(key)
                                print("STUDENT_HOMEWORK_DELETE_MARKER_ONLY", flush=True)
                        else:
                            primary.delete(key)
                    assert not primary.exists(key)
                    secondary = storages["homework_secondary"]
                    if rec.homework_backup_at or rec.homework_backup_attempts:
                        if secondary.exists(key):
                            secondary.delete(key)
                        assert not secondary.exists(key)
            elif ACTION == "readback":
                raise RuntimeError("No upload persisted")
            if ACTION == "cleanup":
                slot = booking.slot
                tutor = slot.tutor
                rec.delete()
                booking.delete()
                assert not slot.bookings.exists()
                slot.delete()
                tutor.delete()
        elif ACTION == "readback":
            raise RuntimeError("Synthetic homework booking missing")
        if ACTION == "cleanup":
            for role in IDS:
                student = account_student(role)
                if student is not None:
                    student.delete()
print("STUDENT_HOMEWORK_FIXTURE_" + ACTION.upper() + "_VERIFIED", flush=True)
