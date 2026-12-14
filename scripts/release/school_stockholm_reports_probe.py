"""A one-off ECS synthetic report check. No production, runtime secrets or external SMTP."""
import hashlib
import io
import os
import re
import traceback
import uuid
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import boto3
import django
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError

ACCOUNT = "110156539003"
REGION = "eu-north-1"
BUCKET = f"amaris-staging-school-uploads-{ACCOUNT}-{REGION}"
PREFIX = f"school-uploads/schools/REPORT-CANARY/{uuid.uuid4().hex}/"
phase = "config"


def exercise(work):
    global phase
    assert os.environ.get("AWS_REGION") == REGION
    assert os.environ.get("SCHOOLS_DEPLOYMENT_ENV") == "staging"
    kms = os.environ["SCHOOLS_UPLOAD_KMS_KEY"]
    assert re.fullmatch(rf"arn:aws:kms:{REGION}:{ACCOUNT}:key/[0-9a-f-]{{36}}", kms)
    assert os.environ["SCHOOLS_UPLOAD_BUCKET"] == BUCKET
    assert not any(os.getenv(name) for name in (
        "AMARIS_RUNTIME_ENV", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"
    ))
    os.environ.update({
        "DJANGO_SETTINGS_MODULE": "amaris_cms.settings",
        "DJANGO_DEBUG": "true",
        "DATABASE_URL": "sqlite:///" + str(Path(work) / "report-check.sqlite3"),
        "SUPABASE_DATABASE_REQUIRED": "false",
    })
    django.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.core.files.storage import storages
    from django.core.management import call_command
    from django.db import connection
    from django.test import override_settings
    from django.utils import timezone
    from openpyxl import load_workbook
    from school_portal.activity import ActivityLogger, STUDENT_EVENTS, TUTOR_EVENTS, UNWIRED_ATTENDANCE_EVENTS
    from school_portal.models import ActivityEvent, GradeLevel, Institution, LearnerEnrollment, UploadJob
    from school_portal.report_tasks import generate_weekly_activity_report
    from school_portal.report_workbooks import FILENAMES, LOCAL, weekly_period
    from school_portal.reports_models import ReportRun, ReportNotificationLog
    from school_portal.smtp_test_fixture import TestMailbox
    from storages.backends.s3 import S3Storage

    class PrivateFixtureArchive(S3Storage):
        def _normalize_name(self, name):
            if not re.fullmatch(r"reports/[0-9-]{10}/(?:students_activity|tutors_activity|weekly_summary)\.xlsx", name):
                raise ValueError("Only this run's synthetic workbooks are permitted")
            return super()._normalize_name(PREFIX + name)

    phase = "disposable_migration"
    assert connection.vendor == "sqlite"
    assert str(connection.settings_dict["NAME"]).startswith(work)
    call_command("migrate", interactive=False, verbosity=0)
    users = get_user_model()
    email = "django-admin-report@example.test"
    users.objects.create_superuser(username="fixture-admin", email=email)
    office = users.objects.create_user(username="fixture-school", email="office@example.test")
    learner_user = users.objects.create_user(username="fixture-student", email="student@example.test")
    tutor = users.objects.create_user(username="fixture-tutor", email="tutor@example.test")
    tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
    unrelated = users.objects.create_user(username="unrelated-staff", email="staff@example.test", is_staff=True)
    assert not unrelated.is_superuser
    now = timezone.now()
    start, end = weekly_period(now)
    when = start + timedelta(hours=3)
    school = Institution.objects.create(
        name="Synthetic school", identifier="REPORT-CANARY", sector="CET", exam_body="CET", province="GP",
        admin_name="Fixture office", admin_email=office.email, admin_cell="+27000000000",
        approved_at=start, exam_body_verified_at=start,
    )
    job = UploadJob.objects.create(
        school=school, uploaded_by=office, status=UploadJob.Status.SUCCEEDED, original_filename="fixture.xlsx",
        sha256="a" * 64, confirmed_at=start, confirmed_by=office, consent_at=start, consent_version="synthetic",
    )
    learner = LearnerEnrollment.objects.create(
        school=school, upload=job, grade=GradeLevel.objects.filter(exam_body="CET", active=True).first(),
        account=learner_user, first_name="Synthetic", last_name="Learner", date_of_birth=date(2000, 1, 1),
        learner_email=learner_user.email, minor_on_upload=False,
    )
    students = set(STUDENT_EVENTS) - UNWIRED_ATTENDANCE_EVENTS
    tutors = set(TUTOR_EVENTS) - UNWIRED_ATTENDANCE_EVENTS
    inbox = TestMailbox()
    try:
        with override_settings(
            SCHOOLS_REPORTS_ENABLED=True, SCHOOLS_REPORTS_SYNTHETIC_ONLY=True, SCHOOLS_REPORTS_EMAIL_ENABLED=True,
            SCHOOLS_REPORTS_ALLOW_TEST_STORAGE=False, SCHOOLS_REPORTS_REGION=REGION,
            SCHOOLS_REPORTS_RECIPIENTS=[email], SCHOOLS_REPORTS_ADMIN_ORIGIN="https://staging.example.test",
            SCHOOLS_ACTIVITY_ENABLED=True, SCHOOLS_SYNTHETIC_ACTIVITY_ONLY=True,
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_HOST="127.0.0.1",
            EMAIL_PORT=inbox.port, EMAIL_HOST_USER="", EMAIL_HOST_PASSWORD="", EMAIL_USE_TLS=False, EMAIL_USE_SSL=False,
            EMAIL_TIMEOUT=6, DEFAULT_FROM_EMAIL="report-test@example.test",
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
                "school_reports": {
                    "BACKEND": "__main__.PrivateFixtureArchive", "OPTIONS": {
                        "bucket_name": BUCKET, "region_name": REGION, "endpoint_url": f"https://s3.{REGION}.amazonaws.com",
                        "addressing_style": "virtual", "signature_version": "s3v4", "location": "", "default_acl": None,
                        "custom_domain": None, "file_overwrite": True, "querystring_auth": True,
                        "object_parameters": {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": kms, "CacheControl": "private, no-store"},
                    },
                },
            },
        ):
            # Entry point executes as python -c; the narrow alias targets only this run's fixture prefix.
            globals()["PrivateFixtureArchive"] = PrivateFixtureArchive
            phase = "record_supported_events"
            with patch("school_portal.activity.timezone.now", return_value=when):
                for key in sorted(students):
                    assert ActivityLogger.learner(user=learner_user, learner=learner, event_type=key,
                                                  object_ref=uuid.uuid4() if STUDENT_EVENTS[key] else None)
                for key in sorted(tutors):
                    assert ActivityLogger.tutor(user=tutor, event_type=key,
                                                object_ref=uuid.uuid4() if TUTOR_EVENTS[key] else None)
                assert not ActivityLogger.tutor(user=tutor, event_type="attendance_marked", object_ref=uuid.uuid4())
            # Only this disposable SQLite database is adjusted to simulate the completed report week.
            assert connection.vendor == "sqlite" and str(connection.settings_dict["NAME"]).startswith(work)
            count = ActivityEvent.objects.filter(user_id__in=(learner_user.pk, tutor.pk)).update(occurred_at=when)
            assert count == len(students) + len(tutors)
            phase = "storage_region"
            storage = storages["school_reports"]
            client = storage.connection.meta.client
            try:
                region_response = client.head_bucket(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT)
            except ClientError as exc:
                assert str(exc.response["Error"]["Code"]) in {"403", "AccessDenied"}
                region_response = exc.response
            assert region_response["ResponseMetadata"]["HTTPHeaders"]["x-amz-bucket-region"] == REGION

            def region_for_fixture(*, Bucket):
                assert Bucket == BUCKET
                return {"LocationConstraint": REGION}

            phase = "scheduled_task_body"
            args = {"friday": end.astimezone(LOCAL).date().isoformat()}
            with patch.object(client, "get_bucket_location", side_effect=region_for_fixture):
                generate_weekly_activity_report.apply(kwargs=args, throw=True)
            run = ReportRun.objects.get()
            assert run.status == ReportRun.Status.SUCCEEDED
            assert run.counts == {"STUDENT": len(students), "TUTOR": len(tutors)}
            assert set(run.artifacts) == set(FILENAMES)
            assert run.notifications.filter(status=ReportNotificationLog.Status.SENT).count() == 2
            phase = "loopback_smtp_readback"
            for role in ("Students", "Tutors"):
                ((recipients, msg),) = inbox.messages(f"Amaris weekly activity report: {role}")
                assert recipients == (email,)
                plain = msg.get_body(preferencelist=("plain",)).get_content()
                assert "/admin/school_portal/reportrun/" in plain
                assert "X-Amz" not in plain and learner_user.email not in plain and tutor.email not in plain
                assert not list(msg.iter_attachments())
                assert msg.get_body(preferencelist=("html",))
            phase = "verify_s3_and_workbooks"
            storage = storages["school_reports"]
            client = storage.connection.meta.client
            outsider = boto3.client("s3", region_name=REGION, config=Config(signature_version=UNSIGNED))
            versions = {}
            for kind, artifact in run.artifacts.items():
                key = PREFIX + artifact["key"]
                metadata = client.head_object(Bucket=BUCKET, Key=key, ExpectedBucketOwner=ACCOUNT)
                assert metadata["ServerSideEncryption"] == "aws:kms" and metadata["SSEKMSKeyId"] == kms
                versions[kind] = metadata["VersionId"]
                with storage.open(artifact["key"], "rb") as file:
                    raw = file.read()
                assert hashlib.sha256(raw).hexdigest() == artifact["sha256"] and len(raw) == artifact["size_bytes"]
                with io.BytesIO(raw) as buf:
                    book = load_workbook(buf, read_only=True)
                    try:
                        if kind in {"students", "tutors"}:
                            rows = book.active.values
                            header = next(rows)
                            event_idx = header.index("Event type")
                            expected = students if kind == "students" else tutors
                            assert sorted(row[event_idx] for row in rows) == sorted(expected)
                        else:
                            assert {"Students", "Tutors"} <= set(book.sheetnames)
                    finally:
                        book.close()
                try:
                    outsider.head_object(Bucket=BUCKET, Key=key)
                except ClientError as exc:
                    assert str(exc.response["Error"]["Code"]) in {"403", "AccessDenied"}
                else:
                    raise AssertionError("A fixture report was public")
            phase = "idempotency"
            with patch.object(client, "get_bucket_location", side_effect=region_for_fixture):
                generate_weekly_activity_report.apply(kwargs=args, throw=True)
            assert ReportRun.objects.count() == 1
            assert len(inbox.messages("Amaris weekly activity report")) == 2
            for kind, artifact in run.artifacts.items():
                saved = client.head_object(Bucket=BUCKET, Key=PREFIX + artifact["key"], ExpectedBucketOwner=ACCOUNT)
                assert saved["VersionId"] == versions[kind]
    finally:
        inbox.close()


try:
    with TemporaryDirectory(prefix="school-report-fixture-") as workspace:
        exercise(workspace)
except Exception as exc:
    print(f"SCHOOL_RUNTIME_FAILED_REPORTS_{phase}_{type(exc).__name__}", flush=True)
    for frame in traceback.extract_tb(exc.__traceback__)[-8:]:
        name = Path(frame.filename).name
        if re.fullmatch(r"[0-9A-Za-z_.<>-]{1,80}", name):
            print(f"SCHOOL_RUNTIME_FAILED_LOCATION_{name}_{frame.lineno}", flush=True)
    raise SystemExit(7) from None
print("SCHOOL_STOCKHOLM_REPORTS_SMTP_AND_PRIVATE_S3_VERIFIED", flush=True)
