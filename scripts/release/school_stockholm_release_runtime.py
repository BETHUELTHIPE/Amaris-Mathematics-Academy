"""Stockholm-only staging school worker bootstrap. No outbound notifications."""
import base64
import hashlib
import io
import json
import os
import secrets
import ssl
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from dotenv import dotenv_values

EXPECTED_REF = "atyhhjwwxgzeurnwayay"
SUPABASE_CA = "-----BEGIN CERTIFICATE-----\nMIIDxDCCAqygAwIBAgIUbLxMod62P2ktCiAkxnKJwtE9VPYwDQYJKoZIhvcNAQEL\nBQAwazELMAkGA1UEBhMCVVMxEDAOBgNVBAgMB0RlbHdhcmUxEzARBgNVBAcMCk5l\ndyBDYXN0bGUxFTATBgNVBAoMDFN1cGFiYXNlIEluYzEeMBwGA1UEAwwVU3VwYWJh\nc2UgUm9vdCAyMDIxIENBMB4XDTIxMDQyODEwNTY1M1oXDTMxMDQyNjEwNTY1M1ow\nazELMAkGA1UEBhMCVVMxEDAOBgNVBAgMB0RlbHdhcmUxEzARBgNVBAcMCk5ldyBD\nYXN0bGUxFTATBgNVBAoMDFN1cGFiYXNlIEluYzEeMBwGA1UEAwwVU3VwYWJhc2Ug\nUm9vdCAyMDIxIENBMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqQXW\nQyHOB+qR2GJobCq/CBmQ40G0oDmCC3mzVnn8sv4XNeWtE5XcEL0uVih7Jo4Dkx1Q\nDmGHBH1zDfgs2qXiLb6xpw/CKQPypZW1JssOTMIfQppNQ87K75Ya0p25Y3ePS2t2\nGtvHxNjUV6kjOZjEn2yWEcBdpOVCUYBVFBNMB4YBHkNRDa/+S4uywAoaTWnCJLUi\ncvTlHmMw6xSQQn1UfRQHk50DMCEJ7Cy1RxrZJrkXXRP3LqQL2ijJ6F4yMfh+Gyb4\nO4XajoVj/+R4GwywKYrrS8PrSNtwxr5StlQO8zIQUSMiq26wM8mgELFlS/32Uclt\nNaQ1xBRizkzpZct9DwIDAQABo2AwXjALBgNVHQ8EBAMCAQYwHQYDVR0OBBYEFKjX\nuXY32CztkhImng4yJNUtaUYsMB8GA1UdIwQYMBaAFKjXuXY32CztkhImng4yJNUt\naUYsMA8GA1UdEwEB/wQFMAMBAf8wDQYJKoZIhvcNAQELBQADggEBAB8spzNn+4VU\ntVxbdMaX+39Z50sc7uATmus16jmmHjhIHz+l/9GlJ5KqAMOx26mPZgfzG7oneL2b\nVW+WgYUkTT3XEPFWnTp2RJwQao8/tYPXWEJDc0WVQHrpmnWOFKU/d3MqBgBm5y+6\njB81TU/RG2rVerPDWP+1MMcNNy0491CTL5XQZ7JfDJJ9CCmXSdtTl4uUQnSuv/Qx\nCea13BX2ZgJc7Au30vihLhub52De4P/4gonKsNHYdbWjg7OWKwNv/zitGDVDB9Y2\nCMTyZKG3XEu5Ghl1LEnI3QmEKsqaCLv12BnVjbkSeZsMnevJPs1Ye6TjjJwdik5P\no/bKiIz+Fq8=\n-----END CERTIFICATE-----\n"
CA_SHA = "700723581420dd1ac98fd7e9ac529f0ef210eadcaf87fc868a3ad7d114c2f3b7"

def parse_bundle(bundle):
    if bundle.lstrip().startswith("{"):
        return json.loads(bundle)
    return dotenv_values(stream=io.StringIO(bundle), interpolate=False)

def database(ca):
    bundle = os.environ.pop("AMARIS_RUNTIME_ENV")
    config = parse_bundle(bundle)
    if not config.get("DATABASE_URL"):
        config = parse_bundle(base64.b64decode(bundle, validate=True).decode())
    db = urlsplit(config["DATABASE_URL"])
    assert db.scheme in ("postgres", "postgresql") and db.password and db.username
    assert db.port in {None, 5432, 6543} and db.path in {"/postgres", "/postgres/"}
    assert db.hostname == f"db.{EXPECTED_REF}.supabase.co" or (
        (db.hostname or "").endswith(".pooler.supabase.com")
        and unquote(db.username).endswith("." + EXPECTED_REF)
    )
    return urlunsplit(db._replace(query=urlencode({
        "sslmode": "verify-full",
        "sslrootcert": str(ca),
        "connect_timeout": 8,
    })))

def broker(ca):
    address = urlsplit(os.environ.pop("AMARIS_SHARED_CELERY_BROKER_URL"))
    assert address.scheme == "rediss" and address.path == "/14" and address.password
    value = os.environ.pop("AMARIS_SHARED_VALKEY_CA").strip()
    if not value.startswith("-----BEGIN CERTIFICATE-----"):
        value = base64.b64decode(value, validate=True).decode("ascii")
    assert value.startswith("-----BEGIN CERTIFICATE-----")
    ca.write_text(value)
    ca.chmod(0o600)
    return urlunsplit(address._replace(query=urlencode({
        "ssl_cert_reqs": "required",
        "ssl_ca_certs": str(ca),
        "ssl_check_hostname": "true",
    })))



def remove_synthetic_excel_fixture(school_id, tag):
    """Delete only verified synthetic rows; PostgreSQL still enforces all real FKs."""
    import re
    from django.contrib.auth import get_user_model
    from django.db import connection, transaction
    from school_portal.models import Institution, LearnerEnrollment, SchoolMember, UploadJob

    assert re.fullmatch(r"canary-[0-9a-f]{32}", tag)
    email = tag + "@example.test"
    with transaction.atomic():
        school = Institution.objects.select_for_update().get(
            pk=school_id, identifier=tag, name="Synthetic school worker check",
            admin_email=email, address="Synthetic address", admin_name="Synthetic office",
            admin_cell="+27000000000", primary_claimant__isnull=True,
        )
        member = SchoolMember.objects.get(school=school, email=email, user__username=tag, user__email=email)
        user = get_user_model().objects.get(pk=member.user_id, username=tag, email=email)
        assert not user.has_usable_password() and not user.is_superuser and not user.is_staff
        assert SchoolMember.objects.filter(school=school).count() == 1
        jobs = list(UploadJob.objects.filter(school=school))
        assert len(jobs) <= 1 and all(
            j.uploaded_by_id == user.pk and j.original_filename == "synthetic.xlsx"
            and j.status in (UploadJob.Status.SUCCEEDED, UploadJob.Status.FAILED, UploadJob.Status.PREVIEW)
            for j in jobs
        )
        learners = list(LearnerEnrollment.objects.filter(school=school))
        assert len(learners) <= 1 and all(
            learner.learner_email == "learner-" + email and learner.account_id is None
            and learner.first_name == "Synthetic" and learner.last_name == "Learner"
            and any(job.pk == learner.upload_id for job in jobs)
            for learner in learners
        )
        # Django's Collector introspects unrelated relationship tables that might not be
        # migrated on this staged image. Each delete below is by a locked, checked fixture ID.
        with connection.cursor() as cursor:
            for row in [*learners, *jobs, member, school, user]:
                table = connection.ops.quote_name(row._meta.db_table)
                pk = connection.ops.quote_name(row._meta.pk.column)
                cursor.execute(f"DELETE FROM {table} WHERE {pk} = %s", (row.pk,))
                assert cursor.rowcount == 1

def remove_previous_excel_fixtures():
    from datetime import datetime
    from django.db.models import Q
    from school_portal.models import Institution

    windows = Q()
    for start, end in (
        ("2026-12-14T09:53:26+00:00", "2026-12-14T09:54:15+00:00"),
        ("2026-12-14T09:56:15+00:00", "2026-12-14T09:57:03+00:00"),
    ):
        windows |= Q(created_at__gte=datetime.fromisoformat(start), created_at__lt=datetime.fromisoformat(end))
    owned = list(Institution.objects.filter(
        windows, name="Synthetic school worker check", identifier__startswith="canary-",
        admin_email__endswith="@example.test", address="Synthetic address", admin_name="Synthetic office",
        admin_cell="+27000000000", primary_claimant__isnull=True,
    ).values_list("pk", "identifier")[:3])
    assert len(owned) <= 2
    for school_id, tag in owned:
        remove_synthetic_excel_fixture(school_id, tag)
    print(f"SCHOOL_PREVIOUS_SYNTHETIC_DATABASE_RECORDS_REMOVED={len(owned)}", flush=True)

def check_registration_preview():
    import uuid

    from django.db import transaction
    from django.test import Client, override_settings
    from django.urls import reverse
    from school_portal.models import DirectoryEntry, SchoolMember

    label = "School staging fixture " + uuid.uuid4().hex
    email = "intake-" + uuid.uuid4().hex + "@example.test"
    with override_settings(
        ALLOWED_HOSTS=["testserver"], SCHOOLS_PORTAL_EMAIL_ENABLED=True,
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    ):
        with transaction.atomic():
            entry = DirectoryEntry.objects.create(
                source="DBE", source_key=label, official_identifier="000000000",
                name=label, kind="SCHOOL", province="GP", town="Fixture town",
                sector="PUBLIC", exam_body="CAPS", status="OPEN", claimable=True,
            )
            client = Client()
            result = client.get(reverse("school_portal:directory-search"), {"q": "000000000"}, secure=True)
            assert result.status_code == 200
            assert any(row["id"] == str(entry.pk) for row in result.json()["results"])
            register = reverse("school_portal:register")
            assert client.get(register, secure=True).status_code == 200
            response = client.post(register, {
                "unlisted": "on", "name": label, "town": "Fixture town", "province": "GP",
                "sector": "PUBLIC", "exam_body": "CAPS", "reported_identifier": "000000001",
                "address": "Test address", "admin_name": "Fixture office", "admin_email": email,
                "admin_cell": "+27712345678", "password": "only-a-disposable-fixture-password-3916!",
            }, secure=True)
            assert response.status_code == 200
            member = SchoolMember.objects.select_related("school").get(email=email)
            assert not member.active and member.school.approved_at is None
            assert member.school.reported_identifier == "000000001"
            assert member.school.identifier.startswith("PENDING-")
            transaction.set_rollback(True)
    assert not SchoolMember.objects.filter(email=email).exists()
    assert not DirectoryEntry.objects.filter(source_key=label).exists()
    print("SCHOOL_STOCKHOLM_REGISTRATION_PRIVATELY_VERIFIED", flush=True)


def check_live_upload(app):
    import hashlib
    import io
    import time
    import uuid

    from django.contrib.auth import get_user_model
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.db import transaction
    from django.utils import timezone
    from openpyxl import Workbook
    from school_portal.models import ExamBody, GradeLevel, Institution, LearnerEnrollment, SchoolMember, Sector, UploadJob
    from school_portal.tasks import process_learner_upload
    from school_portal.uploads import confirm, intake, require_access, upload_storage
    from school_portal.validation import COLUMNS

    tag = "canary-" + uuid.uuid4().hex
    email = tag + "@example.test"
    now = timezone.now()
    grade = GradeLevel.objects.filter(exam_body=ExamBody.CET, active=True).first()
    assert grade is not None
    school = user = job = None
    try:
        print("SCHOOL_SMOKE_STEP_FIXTURE", flush=True)
        with transaction.atomic():
            user = get_user_model().objects.create_user(username=tag, email=email)
            user.set_unusable_password()
            user.save(update_fields=("password",))
            school = Institution.objects.create(
                name="Synthetic school worker check", identifier=tag, exam_body=ExamBody.CET, sector=Sector.CET,
                province="GP", address="Synthetic address", admin_name="Synthetic office", admin_email=email,
                admin_cell="+27000000000", approved_at=now, exam_body_verified_at=now,
            )
            SchoolMember.objects.create(school=school, user=user, email=email, verified_at=now)
        require_access(user, school)
        workbook = Workbook()
        workbook.active.append(list(COLUMNS))
        workbook.active.append(["Synthetic", "Learner", "2000-01-02", grade.label, "learner-" + email, "", "", "", ""])
        buffer = io.BytesIO()
        workbook.save(buffer)
        original = buffer.getvalue()
        print("SCHOOL_SMOKE_STEP_INTAKE", flush=True)
        job = intake(school=school, uploader=user, file=SimpleUploadedFile("synthetic.xlsx", original), consent=True)
        assert job.status == UploadJob.Status.PREVIEW and job.total_rows == 1 and job.converted_key
        assert job.sha256 == hashlib.sha256(original).hexdigest()
        for key, digest in ((job.original_key, job.sha256), (job.converted_key, job.converted_sha256)):
            assert key.startswith(f"school-uploads/schools/{tag}/{job.pk}/")
            with upload_storage().open(key, "rb") as file:
                assert hashlib.sha256(file.read()).hexdigest() == digest
        assert not LearnerEnrollment.objects.filter(upload=job).exists()
        print("SCHOOL_SMOKE_STEP_DISPATCH", flush=True)
        confirm(job_id=job.pk, confirmer=user, dispatch=lambda key: process_learner_upload.apply_async(
            args=[key], queue="school_uploads", retry=False, expires=100,
        ))
        for _ in range(25):
            job.refresh_from_db()
            if job.status in (UploadJob.Status.SUCCEEDED, UploadJob.Status.FAILED):
                break
            time.sleep(3)
        print("SCHOOL_SMOKE_STEP_" + job.status, flush=True)
        assert job.status == UploadJob.Status.SUCCEEDED and job.created_count == 1
        assert LearnerEnrollment.objects.filter(upload=job, school=school, grade=grade, learner_email="learner-" + email).count() == 1
        print("SCHOOL_REAL_WORKER_XLSX_UPLOAD_VERIFIED", flush=True)
    finally:
        if job is not None:
            job.refresh_from_db()
            if job.status in (UploadJob.Status.PROCESSING, UploadJob.Status.QUEUED):
                print("SCHOOL_SYNTHETIC_JOB_STILL_PENDING_NOT_DELETED", flush=True)
        if school is not None and user is not None and (job is None or job.status not in (UploadJob.Status.PROCESSING, UploadJob.Status.QUEUED)):
            print("SCHOOL_SMOKE_STEP_CLEANUP", flush=True)
            remove_synthetic_excel_fixture(school.pk, tag)
            print("SCHOOL_SYNTHETIC_DATABASE_RECORDS_REMOVED", flush=True)

def main(mode):
    assert os.environ.get("AWS_REGION") == "eu-north-1"
    assert os.environ.get("SCHOOLS_DEPLOYMENT_ENV") == "staging"
    stage = "configuration"
    try:
        with tempfile.TemporaryDirectory(prefix="amaris-school-") as work:
            db_ca = Path(work) / "supabase-ca.pem"
            db_ca.write_text(SUPABASE_CA)
            assert hashlib.sha256(db_ca.read_bytes()).hexdigest() == CA_SHA
            db = database(db_ca)
            redis_ca = Path(work) / "valkey-ca.pem"
            redis = broker(redis_ca) if mode in {"worker", "smoke"} else ""
            os.environ.update({
                "DATABASE_URL": db,
                "DATABASE_SSL_REQUIRED": "false",  # sslmode=verify-full is in the validated DSN.
                "DJANGO_SETTINGS_MODULE": "amaris_cms.settings",
                "DJANGO_DEBUG": "false",
                "DJANGO_SECRET_KEY": secrets.token_urlsafe(48),
                "SCHOOLS_PORTAL_ENABLED": "true" if mode in {"worker", "smoke"} else "false",
                "SCHOOLS_SETUP_LINKS_ENABLED": "false",
                "SCHOOLS_PORTAL_EMAIL_ENABLED": "false",
                "SCHOOLS_PAYFAST_SANDBOX_ENABLED": "false",
                "EMAIL_BACKEND": "django.core.mail.backends.dummy.EmailBackend",
            })
            if redis:
                os.environ.update({
                    "CELERY_BROKER_URL": redis,
                    "CELERY_BROKER_READ_URL": redis,
                    "CELERY_BROKER_WRITE_URL": redis,
                    "CELERY_RESULT_BACKEND": "cache+memory://",
                })
            import django
            django.setup()
            from django.db import connection
            from django.db.migrations.executor import MigrationExecutor
            stage = "schema_guard"
            assert connection.vendor == "postgresql"
            assert connection.settings_dict["OPTIONS"]["sslmode"] == "verify-full"
            executor = MigrationExecutor(connection)
            targets = executor.loader.graph.leaf_nodes("school_portal")
            assert targets and not any(app != "school_portal" for (app, _) in targets)
            plan = executor.migration_plan(targets)
            if mode == "migrate":
                names = (
                    "0009_learner_setup_admin_notice",
                    "0010_activityevent_and_school_audit",
                    "0011_weekly_reports",
                    "0012_paid_school_course_grant",
                    "0013_institution_reported_identifier",
                )
                assert ("school_portal", "0008_directory_trigram_and_protection") in executor.loader.applied_migrations
                assert all(m.app_label == "school_portal" and m.name in names and not backward for m, backward in plan)
                assert tuple(m.name for m, _ in plan) == tuple(
                    name for name in names if ("school_portal", name) not in executor.loader.applied_migrations
                )
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout TO '5s'")
                    cursor.execute("SET statement_timeout TO '30s'")
                stage = "school_schema_migrate"
                from django.core.management import call_command
                import contextlib
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    call_command("migrate", "school_portal", interactive=False, verbosity=0)
                assert not MigrationExecutor(connection).migration_plan(targets)
                print("SCHOOL_STAGING_MIGRATIONS_APPLIED", flush=True)
                return
            assert mode in {"worker", "smoke"} and not plan, "apply school schema before starting worker"
            from django.core.checks import ERROR, run_checks
            assert not any(issue.level >= ERROR for issue in run_checks())
            connection.close()
            from celery.signals import worker_ready
            from amaris_cms.celery import app
            assert app.conf.broker_url == redis
            app.conf.update(
                broker_read_url=redis,
                broker_write_url=redis,
                broker_use_ssl={"ssl_cert_reqs": ssl.CERT_REQUIRED, "ssl_ca_certs": str(redis_ca), "ssl_check_hostname": True},
                worker_enable_remote_control=False,
                worker_send_task_events=False,
                task_send_sent_event=False,
            )
            stage = "initial_queue_guard"
            if os.environ.get("SCHOOLS_REQUIRE_EMPTY_QUEUE") == "1":
                from redis import Redis
                with Redis.from_url(redis, socket_connect_timeout=6, socket_timeout=6, ssl_check_hostname=True) as client:
                    assert not any(client.llen("school_uploads" + suffix) for suffix in ("", "\x06\x163", "\x06\x166", "\x06\x169"))
            stage = "worker_connection"
            with app.connection_for_read() as link:
                link.ensure_connection(max_retries=0)
            with app.connection_for_write() as link:
                link.ensure_connection(max_retries=0)

            @worker_ready.connect(weak=False)
            def ready(**_):
                print("STOCKHOLM_SCHOOL_PERSISTENT_WORKER_READY", file=sys.__stdout__, flush=True)

            # WARNING logging avoids logging task arguments. Operate only this queue.
            if mode == "smoke":
                stage = "collect_static_files"
                from django.core.files.storage import FileSystemStorage, storages
                from django.core.management import call_command
                from django.test import override_settings
                with override_settings(STATIC_ROOT=str(Path(work) / "site-static")):
                    assert isinstance(storages["staticfiles"], FileSystemStorage)
                    call_command("collectstatic", interactive=False, verbosity=0)
                    stage = "registration_preview"
                    check_registration_preview()
                stage = "actual_worker_upload"
                check_live_upload(app)
                return
            stage = "worker_run"
            app.worker_main(["worker", "--queues=school_uploads", "--pool=solo",
                             "--concurrency=1", "--loglevel=WARNING", "--without-gossip",
                             "--without-mingle", "--hostname=school-uploads@%h"])
    except Exception as exc:
        cause = exc.__cause__ if exc.__cause__ is not None else exc
        sqlstate = getattr(cause, "sqlstate", None) or "none"
        import re
        if not re.fullmatch(r"[0-9A-Z]{5}|none", sqlstate):
            sqlstate = "none"
        error = type(cause).__name__
        print(f"SCHOOL_RUNTIME_FAILED_{stage}_{type(exc).__name__}_{sqlstate}_{error}", flush=True)
        import traceback
        for frame in traceback.extract_tb(exc.__traceback__)[-8:]:
            filename = Path(frame.filename).name
            if re.fullmatch(r"[0-9A-Za-z_.<>-]{1,80}", filename):
                print(f"SCHOOL_RUNTIME_FAILED_LOCATION_{filename}_{frame.lineno}", flush=True)
        raise SystemExit(7) from None

if __name__ == "__main__":
    main(sys.argv[1])
