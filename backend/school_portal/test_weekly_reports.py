from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.storage import storages
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice
from openpyxl import load_workbook

from .models import ActivityEvent, SchoolArtifactDownload
from .report_workbooks import FILENAMES, ReportEvent, build_workbooks, weekly_period
from .reports_models import ReportNotificationLog, ReportRun
from .tutor_csv import TUTOR_CSV_HEADERS, csv_cell, normalized_cell
from .weekly_reports import (
    ReportUnavailable,
    dispatch_report_notices,
    generate_weekly_report,
    report_storage,
    signed_report_download,
)

NOW = datetime(2026, 12, 11, 5, tzinfo=UTC)
LOCAL_STORAGE = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "school_reports": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
}


class WorkbookTests(SimpleTestCase):
    def test_friday_is_south_african_even_before_utc_midnight(self):
        start, end = weekly_period(datetime(2026, 12, 10, 22, 1, tzinfo=UTC))
        self.assertEqual(end, datetime(2026, 12, 10, 22, tzinfo=UTC))
        self.assertEqual(start, datetime(2026, 12, 3, 22, tzinfo=UTC))
        self.assertEqual(weekly_period(datetime(2026, 12, 10, 21, 59, tzinfo=UTC))[1], start)
        with self.assertRaises(ValueError):
            weekly_period(NOW, friday=date(2026, 12, 12))

    def test_streaming_columns_formats_formula_neutralization_and_previous_week(self):
        start, _ = weekly_period(NOW)
        student = ReportEvent(
            "STUDENT",
            "student-id",
            "=1+1",
            "exercise_completed",
            "exercise 17",
            start,
            80,
            Decimal("75.25"),
            "COMPLETED",
            "Grade 10",
            "Test school",
        )
        previous = ReportEvent(
            "STUDENT",
            "student-id",
            "=1+1",
            "login",
            "",
            start - timedelta(days=3),
            None,
            None,
            "",
        )
        files = {key: BytesIO() for key in FILENAMES}
        figures = build_workbooks([student], [previous], files, max_rows=10)
        self.assertEqual(figures["STUDENT"], {"rows": 1, "active_users": 1, "logins": 0, "total_seconds": 80})
        book = load_workbook(files["students"])
        sheet = book.active
        self.assertEqual(sheet.freeze_panes, "A2")
        self.assertEqual(sheet.auto_filter.ref, "A1:J2")
        self.assertEqual(sheet["A2"].data_type, "s")
        self.assertEqual(sheet["A2"].value, "=1+1")
        self.assertTrue(sheet["G2"].value.endswith("+02:00"))
        summary = load_workbook(files["summary"])["Students"]
        self.assertEqual(summary["D3"].value, 1)
        self.assertEqual(summary["I3"].value, 75.25)
        self.assertEqual(summary["G2"].value, 80)


@override_settings(
    SCHOOLS_DEPLOYMENT_ENV="staging",
    SCHOOLS_REPORTS_ENABLED=True,
    SCHOOLS_REPORTS_SYNTHETIC_ONLY=True,
    SCHOOLS_REPORTS_ALLOW_TEST_STORAGE=True,
    SCHOOLS_REPORTS_EMAIL_ENABLED=True,
    SCHOOLS_REPORTS_ADMIN_ORIGIN="https://staging.example.test",
    STORAGES=LOCAL_STORAGE,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class ReportRunTests(TestCase):
    def setUp(self):
        account = get_user_model()
        self.admin = account.objects.create_superuser(
            username="qa-admin", email="qa-admin@example.test", password="qa-only"
        )
        self.staff = account.objects.create_user(username="qa-staff", email="qa-staff@example.test", is_staff=True)
        self.tutor = account.objects.create_user(
            username="qa-tutor", email="qa-tutor@example.test", first_name="Not exported"
        )
        self.real_tutor = account.objects.create_user(username="real-tutor", email="private@example.com")
        self.start = weekly_period(NOW)[0]

    def event(self, user, at=None):
        ActivityEvent.objects.create(
            user=user,
            role="TUTOR",
            event_type="login",
            duration_seconds=40,
            occurred_at=at if at is not None else self.start,
        )

    def test_one_manifest_and_two_plain_aggregate_emails_for_a_repeated_run(self):
        self.event(self.tutor)
        self.event(self.tutor, self.start - timedelta(days=1))
        self.event(self.real_tutor)
        run = generate_weekly_report(now=NOW)
        dispatch_report_notices(run)
        replay = generate_weekly_report(now=NOW)
        dispatch_report_notices(replay)
        self.assertEqual(run.pk, replay.pk)
        self.assertEqual(run.status, ReportRun.Status.SUCCEEDED)
        self.assertEqual(run.counts, {"STUDENT": 0, "TUTOR": 1})
        with storages["school_reports"].open(run.artifacts["tutors"]["key"], "rb") as handle:
            import hashlib

            raw = handle.read()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), run.artifacts["tutors"]["sha256"])
        self.assertEqual(run.attempts, 1)
        self.assertEqual(ReportRun.objects.count(), 1)
        self.assertEqual(run.notifications.filter(status=ReportNotificationLog.Status.SENT).count(), 2)
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            self.assertEqual(message.to, [self.admin.email])
            self.assertFalse(message.attachments)
            self.assertIn("Open the private Django Admin report", message.body)
            self.assertNotIn("private@example.com", message.body)
            self.assertNotIn("Not exported", message.body)
            self.assertNotIn("X-Amz", message.body)

    @override_settings(SCHOOLS_REPORTS_ATTACH_SYNTHETIC_TUTOR_CSV=True)
    def test_tutor_csv_fields_and_exact_branded_attachment(self):
        import csv
        import io

        # The in-memory test backend keeps immutable keys across test cases.
        # Give this canary a separate report period instead of overwriting.
        canary_now = NOW - timedelta(days=14)
        event_at = weekly_period(canary_now)[0]
        self.event(self.tutor, event_at)
        self.event(self.real_tutor, event_at)
        run = generate_weekly_report(now=canary_now)
        self.assertEqual(run.status, ReportRun.Status.SUCCEEDED, run.failure_code)
        artifact = run.artifacts["tutors-csv"]
        with storages["school_reports"].open(artifact["key"], "rb") as handle:
            raw = handle.read()
        header, row = list(csv.reader(io.StringIO(raw.decode("utf-8"))))
        self.assertEqual(tuple(header), TUTOR_CSV_HEADERS)
        self.assertEqual(header[:4], ["NAME", "SURNAME", "CELL", "EMAIL"])
        self.assertEqual(row[:3], ["Test", f"Tutor {str(self.tutor.pk)[:8]}", ""])
        self.assertTrue(row[3].endswith("@example.test"))
        self.assertNotIn(b"private@example.com", raw)
        self.assertNotIn(b"Not exported", raw)
        dispatch_report_notices(run)
        tutor_mail = next(m for m in mail.outbox if m.subject.endswith("Tutors"))
        self.assertIn("Amaris Mathematics Academy logo", tutor_mail.alternatives[0].content)
        self.assertIn("27 Tshivhase Street", tutor_mail.alternatives[0].content)
        (attached,) = [part for part in tutor_mail.message().walk() if part.get_filename()]
        self.assertEqual(attached.get_filename(), "tutors_activity.csv")
        self.assertEqual(attached.get_payload(decode=True), raw)
        self.assertEqual(normalized_cell("+27710000000"), "0710000000")
        self.assertEqual(normalized_cell("not a number"), "")
        self.assertEqual(csv_cell("  =2+2"), "'  =2+2")

    def test_failed_run_retries_with_backoff_and_only_sends_failure_after_final_attempt(self):
        with patch(
            "school_portal.weekly_reports._write_bundle", side_effect=OSError("fake sensitive exception")
        ) as fail:
            times = [NOW, NOW + timedelta(minutes=1), NOW + timedelta(minutes=3), NOW + timedelta(minutes=7)]
            for index, when in enumerate(times, start=1):
                run = generate_weekly_report(now=when)
                dispatch_report_notices(run)
                self.assertEqual(run.attempts, index)
                self.assertEqual(run.status, ReportRun.Status.FAILED)
                self.assertEqual(run.artifacts, {})
                self.assertEqual(len(mail.outbox), 1 if index == 4 else 0)
                generate_weekly_report(now=when)
            self.assertEqual(fail.call_count, 4)
        self.assertNotIn("fake sensitive exception", mail.outbox[0].body)
        dispatch_report_notices(run)
        self.assertEqual(len(mail.outbox), 1)

    def test_staff_cannot_download_and_superuser_issues_an_audited_private_redirect(self):
        run = generate_weekly_report(now=NOW)
        path = reverse("admin:school_portal_reportrun_download", args=[run.pk, "students"])

        def log_in_mfa(user):
            self.client.force_login(user)
            device = TOTPDevice.objects.create(name="fixture", user=user, confirmed=True)
            session = self.client.session
            session[DEVICE_ID_SESSION_KEY] = device.persistent_id
            session.save()

        log_in_mfa(self.staff)
        self.assertEqual(self.client.get(path, secure=True).status_code, 403)
        log_in_mfa(self.admin)
        key = run.artifacts["students"]["key"]
        with patch(
            "school_portal.reports_admin.signed_report_download",
            return_value=(key, "https://private.example.test/object"),
        ):
            response = self.client.get(path, secure=True)
            self.assertEqual(response.status_code, 302)
            with patch("school_portal.reports_admin.record_download", side_effect=OSError("fake audit failure")):
                with self.assertRaises(OSError):
                    self.client.get(path, secure=True)
        self.assertIn("no-store", response["Cache-Control"])
        event = SchoolArtifactDownload.objects.get()
        self.assertEqual(event.actor_id, self.admin.pk)
        self.assertEqual(event.storage_key, key)

    @override_settings(SCHOOLS_REPORTS_SYNTHETIC_ONLY=False, SCHOOLS_REPORTS_REGION="eu-north-1")
    def test_real_data_fails_closed_outside_verified_cape_town(self):
        with self.assertRaises(ReportUnavailable):
            report_storage(allow_synthetic_sink=True)
        self.assertFalse(ReportRun.objects.exists())

    @override_settings(
        SCHOOLS_REPORTS_REGION="eu-north-1",
        STORAGES={
            **LOCAL_STORAGE,
            "school_reports": {
                "BACKEND": "storages.backends.s3.S3Storage",
                "OPTIONS": {
                    "bucket_name": "fixture-reports",
                    "region_name": "eu-north-1",
                    "querystring_auth": True,
                    "signature_version": "s3v4",
                    "addressing_style": "virtual",
                    "endpoint_url": "https://s3.eu-north-1.amazonaws.com",
                    "access_key": "fixture",
                    "secret_key": "not-a-real-secret",
                    "object_parameters": {
                        "ServerSideEncryption": "aws:kms",
                        "SSEKMSKeyId": "arn:aws:kms:eu-north-1:000000000000:key/fixture",
                    },
                },
            },
        },
    )
    def test_sdk_signs_300_second_private_download_without_contacting_aws(self):
        run = ReportRun.objects.create(
            period_start=self.start,
            period_end=self.start + timedelta(days=7),
            status=ReportRun.Status.SUCCEEDED,
            artifacts={kind: {"key": f"reports/2026-12-11/{name}"} for kind, name in FILENAMES.items()},
        )
        key, url = signed_report_download(run, "summary")
        self.assertEqual(key, "reports/2026-12-11/weekly_summary.xlsx")
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["X-Amz-Expires"], ["300"])
        self.assertIn(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", query["response-content-type"]
        )
