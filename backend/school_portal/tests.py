import csv
import io
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import InMemoryStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook

from .billing import issue_invoice, record_manual, record_payfast
from .forms import SchoolRegistrationForm
from .models import (
    GradeLevel,
    Institution,
    LearnerEnrollment,
    Pricing,
    Province,
    SchoolInvoice,
    SchoolMember,
    Settlement,
    UploadJob,
)
from .notifications import message
from .tasks import deliver_learner_setup, notify_learner_upload, process_learner_upload
from .test_https_client import SchoolHTTPSClient
from .uploads import confirm, intake, process
from .validation import COLUMNS, UploadFormatError, is_minor, normalize_cell, validate_csv, xlsx_as_csv
from .views import SPONSOR_SALT


def file_rows(*rows, name="learners.csv"):
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    return SimpleUploadedFile(name, text.getvalue().encode())


def adult(*, first="A", last="Learner", born="2000-01-01", grade="CET Level 4", email="a@example.test"):
    return (first, last, born, grade, email, "071 234 5678", "", "", "")


def minor(email="", grade="CET Grade 12"):
    return ("B", "Learner", "2012-01-01", grade, email, "", "Guardian", "guardian@example.test", "0712345678")


@override_settings(
    SCHOOLS_PORTAL_ENABLED=True, SCHOOLS_DEPLOYMENT_ENV="staging", SCHOOLS_PORTAL_ORIGIN="https://academy.example.test"
)
class SchoolPortalTests(TestCase):
    client_class = SchoolHTTPSClient

    def setUp(self):
        self.school = Institution.objects.create(
            name="Example CET",
            identifier="123456789",
            exam_body="CET",
            province="GP",
            address="Example street",
            admin_name="Institution Office",
            admin_email="office@example.test",
            admin_cell="+27712345678",
            approved_at=timezone.now(),
            exam_body_verified_at=timezone.now(),
        )
        self.user = get_user_model().objects.create_user(username="school-test", email="office@example.test")
        self.member = SchoolMember.objects.create(
            school=self.school, user=self.user, email=self.user.email, verified_at=timezone.now()
        )
        self.storage = InMemoryStorage()

    def upload(self, *rows):
        return intake(school=self.school, uploader=self.user, file=file_rows(*rows), consent=True, storage=self.storage)

    def approved_upload(self, *rows):
        job = self.upload(*rows)
        self.assertEqual(job.status, UploadJob.Status.PREVIEW)
        with self.captureOnCommitCallbacks(execute=True):
            confirm(job_id=job.pk, confirmer=self.user, dispatch=Mock())
        return process(job.pk, storage=self.storage)

    def test_school_tasks_have_an_explicit_dedicated_queue(self):
        for task in (process_learner_upload, notify_learner_upload, deliver_learner_setup):
            with self.subTest(task=task.name):
                self.assertEqual(task.queue, "school_uploads")

    def test_all_provinces_and_default_catalogs(self):
        for p in Province.values:
            with self.subTest(province=p):
                data = dict(
                    name="Test",
                    unlisted=True,
                    town="Example town",
                    sector="PUBLIC",
                    exam_body="CAPS",
                    province=p,
                    address="Placeholder",
                    admin_name="Office",
                    admin_email="new-office@example.test",
                    admin_cell="0712345678",
                    password="not-a-real-school-password!987",
                )
                self.assertTrue(SchoolRegistrationForm(data).is_valid())
        data["province"] = "XX"
        self.assertIn("province", SchoolRegistrationForm(data).errors)
        self.assertEqual(GradeLevel.objects.count(), 31)
        self.assertEqual(Pricing.objects.filter(months=12, monthly_per_learner=Decimal("450")).count(), 4)

    def test_grade_validation_table_driven(self):
        data = file_rows(adult(), adult(first="C", email="c@example.test", grade="CET Grade 12")).read()
        self.assertFalse(
            validate_csv(
                data, levels=GradeLevel.objects.filter(exam_body="CET", active=True), as_of=date(2026, 12, 14)
            ).errors
        )
        self.assertEqual(
            {
                e["code"]
                for e in validate_csv(
                    data, levels=GradeLevel.objects.filter(exam_body="CAPS", active=True), as_of=date(2026, 12, 14)
                ).errors
            },
            {"grade_not_active_for_school"},
        )
        GradeLevel.objects.filter(exam_body="CET", code="CET-L4").update(active=False)
        self.assertEqual(self.upload(adult()).status, UploadJob.Status.FAILED)

    def test_minor_parent_details_and_adult_without_parent_details(self):
        self.assertTrue(is_minor(date(2008, 12, 15), date(2026, 12, 14)))
        self.assertFalse(is_minor(date(2008, 12, 14), date(2026, 12, 14)))
        good = self.approved_upload(adult(), minor())
        self.assertEqual(good.created_count, 2)
        bad = list(minor())
        bad[7:9] = ["", ""]
        self.assertIn("required_parent_cell", {e["code"] for e in self.upload(bad).errors})

    def test_all_or_nothing_on_invalid_row(self):
        result = self.upload(adult(), adult(first="Future", born="2040-01-01", email="future@example.test"))
        self.assertEqual(result.status, UploadJob.Status.FAILED)
        self.assertEqual(result.rejected_count, 2)
        self.assertTrue(self.storage.exists(result.original_key))
        self.assertFalse(LearnerEnrollment.objects.exists())

    def test_recheck_duplicate_on_confirmation_and_duplicate_worker_delivery(self):
        first = self.upload(adult())
        second = self.approved_upload(adult())
        self.assertEqual(second.created_count, 1)
        self.assertEqual(process(second.pk, storage=self.storage).created_count, 1)
        with self.captureOnCommitCallbacks(execute=True):
            confirm(job_id=first.pk, confirmer=self.user, dispatch=Mock())
        conflict = process(first.pk, storage=self.storage)
        self.assertEqual(conflict.status, UploadJob.Status.FAILED)
        self.assertEqual(LearnerEnrollment.objects.count(), 1)

    def test_storage_failure_stops_processing_and_missing_consent_blocks_upload(self):
        storage = Mock()
        storage.save.side_effect = OSError("unavailable")
        job = intake(school=self.school, uploader=self.user, file=file_rows(adult()), consent=True, storage=storage)
        self.assertEqual(job.errors, [{"row": 0, "code": "storage_unavailable"}])
        self.assertFalse(LearnerEnrollment.objects.exists())
        with self.assertRaises(UploadFormatError):
            intake(school=self.school, uploader=self.user, file=file_rows(adult()), consent=False, storage=self.storage)
        self.assertEqual(UploadJob.objects.count(), 1)

    def test_tenant_and_unverified_email_gate(self):
        other = get_user_model().objects.create_user(username="other", email="other@example.test")
        with self.assertRaises(PermissionDenied):
            intake(school=self.school, uploader=other, file=file_rows(adult()), consent=True, storage=self.storage)
        self.member.verified_at = None
        self.member.save()
        with self.assertRaises(PermissionDenied):
            self.upload(adult())
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("school_portal:dashboard", args=[self.school.pk])).status_code, 404)

    def test_sponsor_receipt_has_no_child_or_school_contact_information(self):
        self.approved_upload(adult(), minor())
        invoice = issue_invoice(self.school)
        self.assertEqual(invoice.total, Decimal("10800.00"))
        token = signing.dumps({"invoice": str(invoice.pk)}, salt=SPONSOR_SALT)
        response = SchoolHTTPSClient().get(reverse("school_portal:sponsor", args=[token]))
        self.assertContains(response, "Example CET")
        for protected in (
            "a@example.test",
            "guardian@example.test",
            "office@example.test",
            "Example street",
            "0712345678",
        ):
            self.assertNotContains(response, protected)

    def test_manual_and_verified_payment_settlement(self):
        self.approved_upload(adult())
        invoice = issue_invoice(self.school)
        with self.assertRaises(PermissionDenied):
            record_manual(
                invoice_id=invoice.pk,
                actor=self.user,
                amount=invoice.total,
                method=Settlement.Method.EFT,
                reference="bank-test",
            )
        payload = dict(
            payment_status="COMPLETE",
            custom_str1="amaris-school-v1",
            amount_gross=str(invoice.total),
            m_payment_id=str(invoice.pk),
            pf_payment_id="synthetic-pf-reference",
        )
        with self.assertRaises(ValidationError):
            record_payfast(payload=payload, verify=Mock(return_value=False))
        self.assertIsNone(SchoolInvoice.objects.get(pk=invoice.pk).paid_at)
        with self.assertRaises(ValidationError):
            record_payfast(payload={**payload, "amount_gross": "1.00"}, verify=Mock(return_value=True))
        for _ in range(2):
            record_payfast(payload=payload, verify=Mock(return_value=True))
        self.assertEqual(Settlement.objects.count(), 1)
        self.assertIsNotNone(SchoolInvoice.objects.get(pk=invoice.pk).paid_at)

    def test_upload_notices_do_not_include_learner_identity(self):
        for job in [self.approved_upload(adult()), self.upload(adult(born="bad"))]:
            for audience in ("school", "admin"):
                _, body = message(job, audience)
                self.assertNotIn("a@example.test", body)
                self.assertNotIn("0712345678", body)
                self.assertNotIn("2000-01-01", body)
            if job.status == UploadJob.Status.FAILED:
                self.assertIn("Row 2: invalid_date_of_birth", message(job, "school")[1])

    def test_xlsx_converted_retained_and_formula_rejected(self):
        workbook = Workbook()
        workbook.active.append(COLUMNS)
        workbook.active.append(adult())
        buffer = io.BytesIO()
        workbook.save(buffer)
        f = SimpleUploadedFile("learners.xlsx", buffer.getvalue())
        job = intake(school=self.school, uploader=self.user, file=f, consent=True, storage=self.storage)
        self.assertEqual(job.status, UploadJob.Status.PREVIEW)
        self.assertTrue(self.storage.exists(job.original_key))
        self.assertTrue(self.storage.exists(job.converted_key))
        workbook.active["A2"] = "=1+1"
        bad = io.BytesIO()
        workbook.save(bad)
        with self.assertRaises(UploadFormatError):
            xlsx_as_csv(bad.getvalue())

    def test_cell_validation(self):
        self.assertEqual(normalize_cell("0712345678"), "+27712345678")
        self.assertEqual(normalize_cell("+27712345678"), "+27712345678")
        for invalid in ("27123", "+44812345678", "0000000000"):
            with self.assertRaises(ValueError):
                normalize_cell(invalid)

    @override_settings(SCHOOLS_PORTAL_ENABLED=False)
    def test_portal_disabled_by_default(self):
        self.assertEqual(self.client.get(reverse("school_portal:register")).status_code, 404)

    def test_staff_without_otp_cannot_access_school_admin(self):
        user = get_user_model().objects.create_superuser(
            username="staff-test", email="staff@example.test", password="z"
        )
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("admin:school_portal_institution_changelist")).status_code, 403)

    def test_signed_in_upload_preview_confirm_and_worker(self):
        from unittest.mock import patch

        self.client.force_login(self.user)
        with patch("school_portal.uploads.upload_storage", return_value=self.storage):
            submitted = self.client.post(
                reverse("school_portal:dashboard", args=[self.school.pk]), {"file": file_rows(adult()), "consent": "on"}
            )
            self.assertEqual(submitted.status_code, 302)
            preview = self.client.get(submitted["Location"])
            self.assertContains(preview, "Ready to confirm")
            self.assertFalse(LearnerEnrollment.objects.exists())
            with patch("school_portal.views.process_learner_upload.apply_async") as task:
                with self.captureOnCommitCallbacks(execute=True):
                    result = self.client.post(submitted["Location"])
                self.assertEqual(result.status_code, 302)
                task.assert_called_once()
            (stored,) = UploadJob.objects.all()
            process(stored.pk)
        self.assertEqual(LearnerEnrollment.objects.filter(school=self.school).count(), 1)

    def test_duplicate_in_batch_and_existing_student_email(self):
        import uuid

        from content.models import StudentRecord

        repeated = self.upload(adult(), adult(first="Another"))
        self.assertIn("duplicate_learner", {e["code"] for e in repeated.errors})
        StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(), email="A@example.test", first_name="Synthetic", last_name="Student"
        )
        existing = self.upload(adult())
        self.assertIn("duplicate_learner", {e["code"] for e in existing.errors})

    @override_settings(
        SCHOOLS_DEPLOYMENT_ENV="staging",
        SCHOOLS_PAYFAST_SANDBOX={
            "enabled": True,
            "merchant_id": "100",
            "merchant_key": "key",
            "passphrase": "test-pass",
            "sources": ["192.0.2.10/32"],
            "trusted_proxies": [],
        },
    )
    def test_sandbox_webhook_rejects_spoofed_source_and_accepts_verified_notification(self):
        from unittest.mock import patch
        from urllib.parse import urlencode

        from content.services.payfast_security import generate_payfast_signature

        self.approved_upload(adult())
        invoice = issue_invoice(self.school)
        data = {
            "m_payment_id": str(invoice.pk),
            "merchant_id": "100",
            "amount_gross": str(invoice.total),
            "payment_status": "COMPLETE",
            "custom_str1": "amaris-school-v1",
            "custom_str2": str(self.school.pk),
            "pf_payment_id": "sandbox-wire-test-id",
        }
        data["signature"] = generate_payfast_signature(data, passphrase="test-pass")
        with patch("school_portal.payfast._provider_validate", return_value=True) as provider:
            destination = reverse("school_portal:payfast-itn")
            forged = self.client.post(
                destination,
                urlencode(data),
                content_type="application/x-www-form-urlencoded",
                REMOTE_ADDR="198.51.100.12",
                HTTP_X_FORWARDED_FOR="192.0.2.10",
            )
            self.assertEqual(forged.status_code, 400)
            provider.assert_not_called()
            accepted = self.client.post(
                destination, urlencode(data), content_type="application/x-www-form-urlencoded", REMOTE_ADDR="192.0.2.10"
            )
            self.assertEqual(accepted.status_code, 200)
            self.assertEqual(Settlement.objects.filter(invoice=invoice).count(), 1)

    def test_postgresql_private_tables_use_row_level_security(self):
        from django.db import connection

        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL.")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT c.relname, c.relrowsecurity FROM pg_class c "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public' AND c.relname LIKE 'school\\_portal\\_%' AND c.relkind='r'"
            )
            tables = dict(cursor.fetchall())
        self.assertGreaterEqual(len(tables), 8)
        self.assertTrue(tables.get("school_portal_learnersetupadminnotice"))
        self.assertTrue(all(tables.values()))

    @override_settings(SCHOOLS_DEPLOYMENT_ENV="production")
    def test_production_cannot_expose_the_pilot(self):
        self.assertEqual(self.client.get(reverse("school_portal:register")).status_code, 404)
